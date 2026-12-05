"""Read-only Schwab streaming DOM recorder and extension loopback endpoint."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from schwab_liquidity import BridgeError, LiquidityStore, normalize_book

PORT = 8766
SYMBOL = re.compile(r'[A-Z][A-Z0-9.-]{0,11}')
INDEXES = {'SPX','SPXW','NDX','DJI','RUT','VIX','XSP','OEX'}
BOOKS = {'NYSE_BOOK','NASDAQ_BOOK'}
ROOT = Path(__file__).resolve().parent


def preference_failure(response):
    """Return only fixed guidance and HTTP status, never a private response body."""
    status = response.status_code
    prefix = f'Schwab userPreference HTTP {status}. '
    if status == 401:
        return BridgeError(prefix + 'Authorization rejected after token refresh. Run START_SCHWAB_HEATMAP.cmd --authorize.', 60)
    if status == 403:
        return BridgeError(prefix + 'Access denied. Check this app\'s Accounts and Trading Production approval, account consent and streaming access in Schwab; then run START_SCHWAB_HEATMAP.cmd --authorize.', 60)
    if status == 429:
        try:
            delay = max(60, min(3600, int(response.headers.get('Retry-After', '60'))))
        except (ValueError, TypeError, OverflowError):
            delay = 60
        return BridgeError(prefix + f'Rate limited. Retrying in at least {delay} seconds.', delay)
    if 500 <= status <= 599:
        return BridgeError(prefix + 'Schwab service unavailable. Retrying automatically.', 60)
    return BridgeError(prefix + 'Unexpected preferences response. Run START_SCHWAB_HEATMAP.cmd --check.', 60)


from chart_reader import analyze, plan_jobs, trusted_origin
from schwab_es_map import ESMap


class SubscriptionSet:
    def __init__(self, core):
        self.core = set(core)
        self.seen = {}
        self.lock = threading.Lock()

    def touch(self, symbol):
        with self.lock:
            now = time.time()
            self.seen = {s:t for s,t in self.seen.items() if now-t<90}
            if symbol not in self.core and symbol not in self.seen and len(self.seen)>=10:
                raise BridgeError('Ten additional symbols are subscribed. Close an unused depth tab and retry shortly.')
            self.seen[symbol] = now

    def symbols(self):
        with self.lock:
            now = time.time()
            return self.core | {s for s,t in self.seen.items() if now-t<90}


class SchwabStream:
    def __init__(self, tokens, store, subscriptions, book_service='auto', cvd=None):
        self.tokens, self.store, self.subscriptions = tokens, store, subscriptions
        self.cvd = cvd
        self.connection="Waiting for schedule"
        self.reconnects=0
        self.service_status={}
        self.history=None
        self.schedule=None
        self.futures="/ES"
        self.es_map = None
        self.services = BOOKS if book_service == 'auto' else {book_service}
        self.stopped = threading.Event()
        self.selected = {}
        self.request_id = 0

    def preferences(self):
        import requests
        token = self.tokens.access_token()
        for attempt in range(2):
            try:
                response = requests.get('https://api.schwabapi.com/trader/v1/userPreference',
                    headers={'Authorization':'Bearer '+token,'Accept':'application/json'},
                    timeout=(4,10),allow_redirects=False)
            except requests.RequestException:
                raise BridgeError('Schwab userPreference network/TLS request failed. Check this PC\'s connection, clock and proxy settings. Retrying.', 30) from None
            if response.status_code == 401 and attempt == 0:
                token = self.tokens.access_token(rejected=token)
                continue
            break
        if response.status_code != 200:
            raise preference_failure(response)
        try:
            info = response.json()['streamerInfo'][0]
            for key in ('schwabClientCustomerId','schwabClientCorrelId','schwabClientChannel','schwabClientFunctionId','streamerSocketUrl'):
                if not isinstance(info[key],str) or not info[key]:
                    raise ValueError()
            url = urlsplit(info['streamerSocketUrl'])
            if url.scheme != 'wss' or not url.hostname or not url.hostname.endswith(('.schwab.com','.schwabapi.com')):
                raise ValueError()
        except (ValueError,KeyError,IndexError,TypeError):
            raise BridgeError('Schwab userPreference HTTP 200, but streaming connection information is missing or invalid. Check account consent and streaming access; then run START_SCHWAB_HEATMAP.cmd --authorize.', 60) from None
        return info, token

    def request(self, service, command, parameters):
        self.request_id += 1
        return {'service':service,'command':command,'requestid':str(self.request_id),
            'SchwabClientCustomerId':self.info['schwabClientCustomerId'],
            'SchwabClientCorrelId':self.info['schwabClientCorrelId'],'parameters':parameters}

    def send(self, ws, service, command, parameters):
        req = self.request(service,command,parameters)
        ws.send(json.dumps({'requests':[req]}))
        return req['requestid']

    def consume(self, frame):
        for message in frame.get('data',[]):
            service = message.get('service')
            if self.history:self.history.put('data',message)
            if message.get('delayed') is True:
                if service == 'LEVELONE_FUTURES' and self.cvd:
                    if self.es_map: self.es_map.gap('Schwab marked ES data delayed.')
                    self.cvd.gap('Schwab marked ES data delayed; CVD paused.')
                else:
                    self.store.gap('Schwab marked these streaming messages as delayed.')
                continue
            for row in message.get('content',[]):
                if not isinstance(row,dict):
                    continue
                if service == 'LEVELONE_FUTURES':
                    if self.cvd:
                        self.cvd.quote(row)
                    if self.es_map: self.es_map.update(row)
                    continue
                symbol = row.get('key') or row.get('0')
                if symbol not in self.subscriptions.symbols():
                    continue
                try:
                    if service in self.services:
                        book = normalize_book(row,service)
                        old = self.selected.get(symbol)
                        previous = self.store.books.get(symbol)
                        if old and old != service and previous and time.time()-previous['t']<30:
                            continue
                        self.selected[symbol]=service
                        self.store.book(book)
                    elif service == 'LEVELONE_EQUITIES':
                        self.store.quote(row)
                except (ValueError,TypeError,KeyError,OverflowError):
                    # Keep the last validated data when an update is malformed.
                    continue

    def connect(self):
        from websockets.sync.client import connect
        self.info, token = self.preferences()
        with connect(self.info['streamerSocketUrl'],open_timeout=10,max_size=16*1024*1024,
                     ping_interval=20,ping_timeout=20) as ws:
            login_id=self.send(ws,'ADMIN','LOGIN',{'Authorization':token,
                'SchwabClientChannel':self.info['schwabClientChannel'],
                'SchwabClientFunctionId':self.info['schwabClientFunctionId']})
            deadline=time.monotonic()+15
            while True:
                if time.monotonic()>deadline:
                    raise BridgeError('Schwab stream login timed out.')
                frame=json.loads(ws.recv(timeout=5))
                response=next((r for r in frame.get('response',[]) if str(r.get('requestid'))==login_id),None)
                if response:
                    if response.get('content',{}).get('code')!=0:
                        raise BridgeError('Schwab stream login was declined. Check streaming authorization.')
                    break
            self.connection="Streaming"
            self.service_status.clear()
            subscribed=set()
            last_message=time.monotonic()
            pending={}
            denied=set()
            if self.es_map or (self.cvd and self.cvd.enabled):
                request_id=self.send(ws,'LEVELONE_FUTURES','SUBS',{
                    'keys':self.futures,'fields':'0,1,2,3,4,5,8,9,10,11,34,37,38'})
                pending[request_id]=('LEVELONE_FUTURES',time.monotonic())
            while not self.stopped.is_set():
                if self.schedule and not self.schedule(time.time()):return
                desired=self.subscriptions.symbols()
                for symbol in subscribed-desired:
                    self.store.unsubscribe(symbol)
                for command,changes in [('ADD',desired-subscribed),('UNSUBS',subscribed-desired)]:
                    if changes:
                        for service in sorted(self.services | {'LEVELONE_EQUITIES'}):
                            if service in denied:
                                continue
                            fields='0,1,2,3' if service in BOOKS else '0,1,2,3,4,5,8,9,34,35,37,38'
                            request_command='SUBS' if command=='ADD' and not subscribed else command
                            parameters={'keys':','.join(sorted(changes))}
                            if command!='UNSUBS':
                                parameters['fields']=fields
                            request_id=self.send(ws,service,request_command,parameters)
                            pending[request_id]=(service,time.monotonic())
                subscribed=desired
                try:
                    frame=json.loads(ws.recv(timeout=1))
                except TimeoutError:
                    if time.monotonic()-last_message>60:
                        raise BridgeError('Schwab stream went quiet. Reconnecting.')
                    continue
                last_message=time.monotonic()
                for result in frame.get('response',[]):
                    request_id=str(result.get('requestid'))
                    pending.pop(request_id,None)
                    service=result.get('service')
                    self.service_status[str(service)]=result.get('content',{}).get('code')
                    if result.get('content',{}).get('code')!=0:
                        denied.add(service)
                        if service == 'LEVELONE_FUTURES' and self.cvd:
                            if self.es_map: self.es_map.gap('Schwab declined ES futures quotes.')
                            self.cvd.gap('Schwab declined LEVELONE_FUTURES. Check real-time CME futures data access for this account/app.')
                            continue
                        with self.store.lock:
                            self.store.message='Schwab declined '+str(service)+'. Check Level Two streaming access.'
                for request_id,(service,started) in list(pending.items()):
                    if service == 'LEVELONE_FUTURES' and time.monotonic()-started>20:
                        pending.pop(request_id,None)
                        denied.add(service)
                        if self.cvd:
                            self.cvd.gap('ES futures subscription timed out. Stock DOM continues; check futures data access.')
                if any(time.monotonic()-started>20 for _,started in pending.values()):
                    raise BridgeError('Schwab subscription acknowledgement timed out.')
                self.consume(frame)
                self.store.flush()

    def run(self):
        retry=3
        previous_message=None
        while not self.stopped.is_set():
            minimum_retry=0
            try:
                if self.schedule and not self.schedule(time.time()):
                    self.connection="Outside collection schedule"
                    self.stopped.wait(10)
                    continue
                self.connect()
            except BridgeError as exc:
                message=str(exc)
                minimum_retry=exc.retry_seconds
            except Exception:
                # SDK/network exceptions may contain authorization data.
                message='Schwab stream disconnected. Check connectivity and local authorization. Retrying.'
            else:
                message='Schwab stream stopped.'
            self.connection=message
            self.reconnects+=1
            if self.history:self.history.put('gap',message)
            self.store.gap(message)
            if self.es_map: self.es_map.gap(message)
            if self.cvd:
                self.cvd.gap(message)
            self.selected.clear()
            if message != previous_message:
                print(message,flush=True)
                previous_message=message
            self.stopped.wait(max(retry,minimum_retry))
            retry=min(60,retry*2)


class DepthHandler(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def allowed(self):
        origin=self.headers.get('Origin','')
        return (self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}' and
                (not origin or re.fullmatch(r'chrome-extension://[a-p]{32}',origin)))

    def do_POST(self):
        if self.path!='/v2/chart-reader' or not self.allowed() or not trusted_origin(self.headers.get('Origin','')):
            self.send_payload(403,{'message':'Set OPENAI_EXTENSION_ID to this extension ID in the local .env and restart.'})
            return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<3100000 or self.headers.get_content_type()!='application/json':
                raise ValueError()
            payload=json.loads(self.rfile.read(length))
            if not isinstance(payload,dict): raise ValueError()
            if payload.get('action') == 'start':
                code,result=plan_jobs.start(payload)
            elif payload.get('action') == 'result':
                code,result=plan_jobs.result(payload.get('ticket'))
            else:
                code,result=analyze(payload)
        except (ValueError,UnicodeError):
            code,result=400,{'message':'Invalid chart analysis request.'}
        self.send_payload(code,result)

    def do_OPTIONS(self):
        if self.path=='/v2/chart-reader' and self.allowed() and trusted_origin(self.headers.get('Origin','')):
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin',self.headers['Origin'])
            self.send_header('Access-Control-Allow-Headers','Content-Type')
            self.send_header('Access-Control-Allow-Methods','POST')
            self.send_header('Access-Control-Allow-Private-Network','true')
            self.end_headers()
            return
        if not self.allowed() or not self.headers.get('Origin') or urlsplit(self.path).path not in {'/v2/depth','/v2/cvd'}:
            self.send_error(403)
            return
        if self.headers.get('Access-Control-Request-Method')!='GET' or self.headers.get('Access-Control-Request-Headers','').lower()!='x-quant-desk':
            self.send_error(403)
            return
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin',self.headers['Origin'])
        self.send_header('Access-Control-Allow-Headers','X-Quant-Desk')
        self.send_header('Access-Control-Allow-Methods','GET')
        if self.headers.get('Access-Control-Request-Private-Network')=='true':
            self.send_header('Access-Control-Allow-Private-Network','true')
        self.end_headers()

    def do_GET(self):
        if self.path=='/recorder' and self.allowed() and not self.headers.get('Origin'):
            from recorder_ops import dashboard_page
            body=dashboard_page(self.server).encode()
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not self.allowed() or self.headers.get('X-Quant-Desk')!='depth-v2':
            self.send_error(403)
            return
        url=urlsplit(self.path)
        if url.path not in {'/v2/depth','/v2/cvd'}:
            self.send_error(404)
            return
        try:
            params=parse_qs(url.query)
            symbol=params.get('symbol',[''])[0]
            if url.path == '/v2/cvd':
                if getattr(self.server,'history',None):
                    if not self.server.cvd.enabled:raise BridgeError('CVD disabled in recorder settings.')
                    source=params.get('source',['auto'])[0]
                    if SYMBOL.fullmatch(symbol) and symbol not in INDEXES:self.server.subscriptions.touch(symbol)
                    automatic=source=='auto'
                    allowed=set(self.server.streamer.futures.split(','))|self.server.subscriptions.symbols()
                    default='/ES' if (symbol in {'SPX','SPXW','SPY','XSP'} or re.fullmatch(r'ES(?:1!|[HMUZ]20[0-9]{2})',symbol)) else symbol
                    if source=='auto':source=default
                    if source not in allowed:raise BridgeError('Select a configured recorder source.')
                    day=params.get('day',[None])[0] or None
                    scope=params.get('scope',['full'])[0]
                    payload=self.server.history.view(symbol,source,day,scope)
                    if automatic and default=='/ES' and source=='/ES' and not day and not payload['available'] and '/MES' in allowed:
                        fallback=self.server.history.view(symbol,'/MES',day,scope)
                        if fallback['available']:payload=fallback
                    if re.fullmatch(r'ES[HMUZ]20[0-9]{2}',symbol):
                        from schwab_es_map import contract_name
                        if contract_name(payload['contract'])!=symbol:raise BridgeError('Recorder contract differs from the chart.')
                    payload['connection']=self.server.streamer.connection
                    payload['profile']=self.server.history.profile(payload['source'],payload['contract'],payload['session'],scope,until=time.time())
                else:
                    if symbol not in {'SPX','SPXW','SPY','XSP','ES1!'}:raise BridgeError('ES proxy unavailable on this chart.')
                    payload=self.server.cvd.view(symbol)
                code=200
            else:
                payload=self.depth_payload(symbol,params)
                code=200
        except (ValueError,BridgeError) as exc:
            payload={'message':str(exc) if isinstance(exc,BridgeError) else 'Choose a stock or ETF and a valid chart time window.'}
            code=400
        self.send_payload(code,payload)

    def depth_payload(self,symbol,params):
        now=time.time()
        start=float(params.get('from',[now-3600])[0])
        end=float(params.get('to',[now])[0])
        if symbol=='SPX' and 0<=start<=end<now+3600:
            if self.server.es_map is None:raise BridgeError('ES mapping disabled')
            return self.server.es_map.cash_view(max(now-86400*365,start),end)
        if re.fullmatch(r'ES(?:1!|[HMUZ]20[0-9]{2})',symbol) and 0<=start<=end<now+3600:
            if self.server.es_map is None:
                raise BridgeError("ES map disabled in recorder settings.")
            return self.server.es_map.view(symbol,max(now-86400*365,start),end)
        if not SYMBOL.fullmatch(symbol) or symbol in INDEXES or not (0<=start<=end<now+3600):
            raise ValueError()
        self.server.subscriptions.touch(symbol)
        return self.server.store.view(symbol,max(now-86400*365,start),end)

    def send_payload(self,code,payload):
        encoded=json.dumps(payload,allow_nan=False,separators=(',',':')).encode()
        self.send_response(code)
        if self.headers.get('Origin'):
            self.send_header('Access-Control-Allow-Origin',self.headers['Origin'])
            self.send_header('Vary','Origin')
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(encoded)))
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except (BrokenPipeError,ConnectionResetError):
            pass


def main():
    from dotenv import load_dotenv
    from schwab_dom_auth import SchwabTokens
    config_file=Path(os.getenv('QD_CONFIG_FILE') or ROOT/'.env')
    load_dotenv(config_file,override=False)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbols',default=os.getenv('SCHWAB_DOM_SYMBOLS','SPY,QQQ'))
    parser.add_argument('--book',choices=['auto',*sorted(BOOKS)],default=os.getenv('SCHWAB_BOOK_SERVICE','auto'))
    parser.add_argument('--setup-this-pc',action='store_true')
    parser.add_argument('--authorize',action='store_true')
    parser.add_argument('--check',action='store_true',help='Check OAuth and streaming preferences once without starting the recorder.')
    args=parser.parse_args()
    symbols=[s.strip().upper() for s in args.symbols.split(',')]
    if not symbols or len(symbols)>10 or any(not SYMBOL.fullmatch(s) or s in INDEXES for s in symbols):
        parser.error('Choose up to ten stock/ETF symbols, for example SPY,QQQ.')
    if args.authorize or args.setup_this_pc:
        from schwab_dom_setup import authorize
        authorize(local_only=args.setup_this_pc)
        load_dotenv(config_file,override=True)
    local_mode=False
    if config_file.is_file():
        from dotenv import dotenv_values
        local_mode=dotenv_values(config_file).get('QD_TOKEN_STORE')=='local'
    config=lambda key:'local' if local_mode and key=='QD_TOKEN_STORE' else os.getenv(key,'').strip()
    tokens=SchwabTokens.from_config(config)
    if not tokens:
        parser.exit(2,'Add SCHWAB_CLIENT_ID and SCHWAB_CLIENT_SECRET in this folder\'s .env, or run with --authorize.\n')
    # The unattended recorder retries OAuth inside the stream loop.
    if args.setup_this_pc:return
    if args.check:
      try:
        tokens.access_token()
      except BridgeError as exc:
        parser.exit(2,str(exc)+'\n')
    if args.check:
        print('OAuth access token available. Checking Schwab streaming preferences…',flush=True)
        try:
            SchwabStream(tokens,None,SubscriptionSet(symbols),args.book).preferences()
        except BridgeError as exc:
            parser.exit(2,str(exc)+'\n')
        print('PASS: userPreference HTTP 200 with valid streaming connection information.',flush=True)
        print('Next: start START_SCHWAB_HEATMAP.cmd and check live book service responses. This check does not verify depth entitlement or live liquidity.',flush=True)
        return
    try:
        server=ThreadingHTTPServer(('127.0.0.1',PORT),DepthHandler)
    except OSError:
        parser.exit(2,f'Port {PORT} is busy. Stop the older heatmap recorder and try again.\n')
    folder=ROOT/'monitor_data'/'runtime'
    folder.mkdir(parents=True,exist_ok=True)
    store=LiquidityStore(folder/'schwab-dom.sqlite3')
    subscriptions=SubscriptionSet(symbols)
    from schwab_cvd import FuturesCVD
    cvd=FuturesCVD(enabled=os.getenv('SCHWAB_CVD_ENABLED','1').strip()!='0')
    streamer=SchwabStream(tokens,store,subscriptions,args.book,cvd)
    server.store,server.subscriptions=store,subscriptions
    server.cvd=cvd
    es_enabled=os.getenv('SCHWAB_ES_MAP_ENABLED','1' if cvd.enabled else '0').strip()!='0'
    server.es_map=streamer.es_map=ESMap(tokens,folder/'schwab-es-top.sqlite3') if es_enabled else None
    from recorder_history import History
    from recorder_schedule import current
    from recorder_ops import Maintenance
    streamer.schedule=current
    streamer.futures=','.join(dict.fromkeys(s.strip().upper() for s in os.getenv('QD_FUTURES','/ES,/MES,/NQ,/MNQ').split(',') if re.fullmatch(r'/[A-Z0-9]{1,8}',s.strip().upper())))
    if not streamer.futures:raise BridgeError('Invalid QD_FUTURES.')
    server.history=streamer.history=History(folder/'market-history.sqlite3')
    server.streamer=streamer
    server.history.start()
    maintenance=Maintenance(server.history,folder,streamer.stopped)
    maintenance.streamer=streamer
    server.maintenance=maintenance
    maintenance.start()
    if streamer.es_map and os.getenv('QD_RECORD_BASIS','1')!='0':
        def record_cash_basis():
            from recorder_schedule import ET,exchange_windows
            from datetime import datetime
            while not streamer.stopped.wait(15):
                try:
                    now=time.time()
                    day=datetime.fromtimestamp(now,ET).date()
                    if streamer.connection=='Streaming' and any(a<=now<b for _,a,b,_ in exchange_windows(day,'NYSE')):
                        streamer.es_map.current_basis()
                except Exception:
                    continue
        threading.Thread(target=record_cash_basis,daemon=True,name='cash-futures-basis').start()
    worker=threading.Thread(target=streamer.run,daemon=True)
    worker.start()
    print('Schwab DOM recorder · '+','.join(symbols)+' · 127.0.0.1:'+str(PORT),flush=True)
    print('Keep this window open. Select Schwab DOM in TradingView. Ctrl+C stops recording.',flush=True)
    print('ES estimated CVD '+('enabled' if cvd.enabled else 'disabled')+'; requires futures streaming access. Counts observed trades only.',flush=True)
    pidfile=folder/'recorder.pid'
    stopfile=folder/'recorder.stop'
    pidfile.write_text(str(os.getpid()),encoding='ascii')
    def supervise():
        while not streamer.stopped.wait(1):
            try:
                if not server.history.error and not (stopfile.exists() and stopfile.read_text().strip()==str(os.getpid())):continue
            except OSError:continue
            server.shutdown()
            return
    threading.Thread(target=supervise,daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        streamer.stopped.set()
        worker.join(timeout=20)
        server.history.put('gap','Recorder stopped')
        server.history.close()
        store.gap('Recorder stopped.')
        if streamer.es_map: streamer.es_map.gap('Recorder stopped.')
        cvd.gap('Recorder stopped.')
        pidfile.unlink(missing_ok=True)
        stopfile.unlink(missing_ok=True)
        server.server_close()
    if server.history.error:raise BridgeError(server.history.error)


if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BridgeError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit('Schwab recorder stopped. Check dependencies, private settings and token-store access.')
