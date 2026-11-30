"""Official Webull OpenAPI market-data adapter. Production data, read-only calls."""
from __future__ import annotations
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from data_utils import DataError, BudgetPause, field, number, records, reported_delay, safe_error, utc
from market_session import ET, rth_bounds
from settings import Settings

UTC = timezone.utc
ETF_SYMBOLS = {'SPY','QQQ','IWM','DIA','VOO','IVV','SPLG','SPYM','VTI','TLT','GLD','IBIT','TQQQ','SQQQ','SOXL','SOXS'}


class WebullSymbolUnavailable(DataError):
    """Webull explicitly rejected the symbol in this request's category."""


def category_for(ticker, configured='AUTO'):
    # Tested against the Webull OpenAPI SPX snapshot and M1 bar endpoints.
    # The public stock reference does not yet enumerate US_INDEX; isolate it
    # to SPX rather than assuming other indices have the same coverage.
    if ticker == 'SPX':
        return 'US_INDEX'
    if ticker in ('SPXW','XSP','NDX','DJI','VIX','RUT'):
        raise DataError('Webull index price is validated only for SPX. Use Schwab or Tradytics for this index.')
    return ('US_ETF' if ticker in ETF_SYMBOLS else 'US_STOCK') if configured == 'AUTO' else configured


def _rows(payload, symbol=None):
    return records(payload, symbol)


def _utc(value):
    return utc(value)


def normalize_quote(payload, ticker, *, now=None):
    now = utc(now or datetime.now(UTC))
    rows = records(payload, ticker)
    if len(rows) != 1 or rows[0].get('symbol') != ticker:
        raise DataError('Stock snapshot ticker mismatch')
    row = rows[0]
    price = number(row.get('price'), 'Webull last price', minimum=.000001)
    trade_time = utc(row['last_trade_time']) if row.get('last_trade_time') else None
    quote_time = utc(row['quote_time']) if row.get('quote_time') else None
    if not (trade_time or quote_time):
        raise DataError('Webull snapshot has no trade or quote timestamp')
    if any((now-stamp).total_seconds() < -5 for stamp in (trade_time, quote_time) if stamp):
        raise DataError('Snapshot timestamp is in the future; check the PC clock')
    def optional(key):
        return number(row[key], key, minimum=0) if row.get(key) not in (None,'') else None
    bid, ask = optional('bid'), optional('ask')
    midpoint = (bid+ask)/2 if bid and ask and ask >= bid else None
    return {'ticker':ticker,'spot':price,'last_price':price,'bid':bid,'ask':ask,'midpoint':midpoint,
            'spread':ask-bid if midpoint is not None else None,'price_time_utc':trade_time.isoformat() if trade_time else None,
            'quote_time_utc':quote_time.isoformat() if quote_time else None,'received_utc':now.isoformat(),
            'delay_minutes':reported_delay(payload,ticker),'pre_close':optional('pre_close'),
            'change':number(row['change'],'price change') if row.get('change') not in (None,'') else None,
            'trade_status':row.get('trade_status'),'source':'WEBULL_OPENAPI'}


@lru_cache(maxsize=64)
def _bounds(day):
    return rth_bounds(day)


def normalize_candles(payload,ticker,*,interval_minutes=1,now=None):
    now = utc(now or datetime.now(UTC))
    parsed=[]
    for row in records(payload,ticker):
        if not isinstance(row,dict): raise DataError('Invalid candle record')
        if (row.get('closed') is False or row.get('forming') is True
                or field(row, 'trading_session', 'trading_sessions') not in (None, 'RTH')):
            continue
        ts=utc(field(row,'time','timestamp','time_utc'))
        if ts.second or ts.microsecond: raise DataError('Bar timestamp is not a whole minute')
        values={k:number(row.get(k),k,minimum=0) for k in ('open','high','low','close')}
        # Webull returns an index volume field, but it is not SPX share volume.
        # Do not turn it into share VWAP, a volume profile, or share CVD.
        values['volume'] = None if ticker == 'SPX' else number(row.get('volume'),'volume',minimum=0)
        if min(values[k] for k in ('open','high','low','close')) <= 0 or values['high'] < max(values['open'],values['close'],values['low']) or values['low'] > min(values['open'],values['close'],values['high']):
            raise DataError('Invalid Webull OHLCV values')
        bounds=_bounds(ts.astimezone(ET).date().isoformat())
        if not bounds or ts < bounds[0] or ts+timedelta(minutes=interval_minutes) > bounds[1]: continue
        if ts+timedelta(minutes=interval_minutes) > now: continue
        vwap = row.get('vwap')
        if vwap not in (None, ''):
            values['vwap'] = number(vwap, 'bar VWAP', minimum=.000001)
        parsed.append({'time_utc':ts.isoformat(),**values,'closed':True})
    parsed.sort(key=lambda x:x['time_utc'])
    if len({r['time_utc'] for r in parsed}) != len(parsed): raise DataError('Duplicate Webull candles')
    if not parsed: raise DataError('No completed RTH candles returned')
    return {'candles':parsed,'delay_minutes':reported_delay(payload,ticker),'received_utc':now.isoformat(),
            'last_bar_utc':parsed[-1]['time_utc'],'interval_minutes':interval_minutes}


def aggregate_candles(candles,minutes):
    """Align to each session open; reject missing or incomplete buckets."""
    if minutes == 1: return candles
    if minutes not in (3,5,15,60): raise DataError('Unsupported candle aggregation')
    buckets={}
    for bar in candles:
        ts=utc(bar['time_utc']);bounds=_bounds(ts.astimezone(ET).date().isoformat())
        if not bounds: continue
        offset=int((ts-bounds[0]).total_seconds()//60)
        key=bounds[0]+timedelta(minutes=(offset//minutes)*minutes)
        buckets.setdefault(key,[]).append(bar)
    result=[]
    for key,group in sorted(buckets.items()):
        group.sort(key=lambda x:x['time_utc'])
        if len(group)!=minutes or any(utc(row['time_utc'])!=key+timedelta(minutes=i) for i,row in enumerate(group)): continue
        result.append({'time_utc':key.isoformat(),'open':group[0]['open'],'high':max(x['high'] for x in group),
                       'low':min(x['low'] for x in group),'close':group[-1]['close'],
                       'volume':sum(x['volume'] for x in group) if all(x['volume'] is not None for x in group) else None,
                       'closed':True})
    return result


class WebullSDKAdapter:
    def __init__(self,settings=None,*,data=None,app_key=None,app_secret=None,region=None,authorize=False):
        self.settings=settings or Settings.load()
        self._auth = None
        self.last_success = None
        self.last_auth_error = None
        self.last_auth_check = None
        self.last_auth_error_at = None
        self._request_errors = {}
        self._diagnostic_lock = threading.Lock()
        self._renew_at = float("inf")
        self._auth_lock = threading.Lock()
        if data is not None: self.data=data;return
        key = app_key if app_key is not None else os.getenv('WEBULL_APP_KEY')
        secret = app_secret if app_secret is not None else os.getenv('WEBULL_APP_SECRET')
        if not key or not secret or 'your_' in key.lower() or 'your_' in secret.lower():
            raise DataError('Add your existing WEBULL_APP_KEY and WEBULL_APP_SECRET to the local .env, then reconnect.')
        if (region or os.getenv('WEBULL_REGION','us'))!='us': raise DataError('This adapter supports the Webull US region')
        from webull_auth import WebullAuthorization
        from webull.core.client import ApiClient
        from webull.data.data_client import DataClient
        api=ApiClient(key,secret,'us',connect_timeout=3,timeout=8,auto_retry=False,
                      token_check_duration_seconds=20,token_check_interval_seconds=2)
        api.add_endpoint('us',self.settings.endpoint)
        # SDK defaults can log signed requests. Silence before initialization.
        logger=logging.getLogger('webull.core')
        logger.handlers.clear();logger.addHandler(logging.NullHandler());logger.propagate=False;logger.disabled=True
        api.set_stream_logger(log_level=logging.CRITICAL+1)
        api.set_logger(logger)
        self._api, self._factory = api, DataClient
        self._auth = WebullAuthorization(key, secret, self.settings.endpoint,
                                         self.settings.webull_auth_dsn, self.settings.webull_auth_path)
        self.data = self._auth.initialize(api, DataClient, authorize=authorize)
        self.last_auth_check = datetime.now(UTC).isoformat()
        self._renew_at = self._next_check()

    def _next_check(self):
        # Some accounts return a duration without an absolute expiry. Periodically
        # revalidate the shared token through the existing serialized, read-only path.
        remaining = 3600
        if self._auth.expires:
            remaining = max(60, (self._auth.expires - datetime.now(UTC)).total_seconds() - 300)
        return time.monotonic() + remaining

    def _check_authorization(self):
        if self._auth and time.monotonic() >= self._renew_at:
            with self._auth_lock:
                if time.monotonic() >= self._renew_at:
                    try:
                        self.data = self._auth.initialize(self._api, self._factory)
                    except Exception as exc:
                        self.last_auth_error = safe_error(exc)
                        self.last_auth_error_at = datetime.now(UTC).isoformat()
                        self._renew_at = time.monotonic() + 30
                        self._auth_failed = True
                    else:
                        self._renew_at = self._next_check()
                        self._auth_failed = False
                        self.last_auth_check = datetime.now(UTC).isoformat()
                        self.last_auth_error = None
                        self.last_auth_error_at = None
        if getattr(self, "_auth_failed", False):
            raise DataError(self.last_auth_error)

    def request_errors(self):
        with self._diagnostic_lock:
            return [dict(item) for item in self._request_errors.values()]

    def request(self,label,method,limiter,*,budget_reserve=0,**kwargs):
        self._check_authorization()
        if budget_reserve:
            limiter.acquire(reserve=budget_reserve)
        else:
            limiter.acquire()
        response=None
        try:
            response=method(**kwargs);status=getattr(response,'status_code',None)
        except Exception as exc:
            getter=getattr(exc,'get_http_status',None)
            status=getter() if callable(getter) else None
            code_getter = getattr(exc, 'get_error_code', None)
            if callable(code_getter) and code_getter() == 'INVALID_SYMBOL':
                status_text = f'HTTP {status} ' if isinstance(status, int) and 400 <= status < 600 else ''
                raise WebullSymbolUnavailable(f'{label}: {status_text}(INVALID_SYMBOL). '
                                              'This endpoint rejected the symbol and category.') from None
            if status not in (401,403,429):
                raise DataError(safe_error(exc)) from None
        if status==429:
            try: wait=max(5,min(300,float(getattr(response,'headers',{}).get('Retry-After',60))))
            except (ValueError,TypeError): wait=60
            if callable(getattr(limiter,'cooldown',None)): limiter.cooldown(wait)
            raise BudgetPause(wait,f'{label}: Webull HTTP 429; automatic cooldown')
        if status == 401 and self._auth:
            # A product permission denial can use 401 too. Only a failed token
            # validation blocks all readers. Schedule verification without
            # extending the deadline on each denied request.
            self._renew_at = min(self._renew_at, time.monotonic() + 30)
        if status != 200:
            with self._diagnostic_lock:
                self._request_errors[label] = {"Request": label, "HTTP status": status,
                                              "Failed at (UTC)": datetime.now(UTC).isoformat()}
                if len(self._request_errors) > 32:
                    self._request_errors.pop(next(iter(self._request_errors)))
        if status!=200:
            hint='Check API key/secret and token authorization.' if status==401 else 'Check the separate OpenAPI market-data subscription.' if status==403 else 'Check endpoint permissions and SDK version.'
            raise DataError(f'{label}: HTTP {status}. {hint}')
        try:
            payload = response.json()
        except (ValueError, TypeError):
            raise DataError(f'{label}: invalid JSON') from None
        with self._diagnostic_lock:
            self.last_success = datetime.now(UTC).isoformat()
            self._request_errors.pop(label, None)
        return payload

    def quote_batch(self, symbols, category, limiter):
        return self.request('Stock snapshot', self.data.market_data.get_snapshot, limiter, symbols=list(symbols),
                            category=category, extend_hour_required=False, overnight_required=False)

    def history_batch(self, symbols, category, count, limiter):
        return self.request('One-minute candles', self.data.market_data.get_batch_history_bar, limiter,
                            symbols=list(symbols), category=category, timespan='M1', count=str(count),
                            real_time_required=True, trading_sessions='RTH')

    def fetch_quote(self,ticker,limiter):
        raw=self.quote_batch([ticker], category_for(ticker,self.settings.category), limiter)
        return normalize_quote(raw,ticker)

    def fetch_history(self,ticker,limiter):
        started = datetime.now(UTC)
        raw=self.history_batch([ticker], category_for(ticker,self.settings.category), self.settings.history_count, limiter)
        return normalize_candles(raw,ticker,now=started)

    def fetch(self,ticker,limiter):
        return {**self.fetch_quote(ticker,limiter),'data_status':'PRICE_ONLY',
                'reason':'V1.9 dashboard schedules option collection independently.'}

    def fetch_candles(self,ticker,interval,count,limiter):
        minutes={'1m':1,'3m':3,'5m':5,'15m':15,'1h':60}.get(interval)
        if minutes is None: raise DataError('Unsupported candle interval')
        return aggregate_candles(self.fetch_history(ticker,limiter)['candles'],minutes)[-count:]


def create_adapter(): return WebullSDKAdapter()
