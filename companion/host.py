"""Run under Chrome Native Messaging, or manually with --direct for fixture polling."""
import os
import sys
import struct
import threading
import hmac
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import re
import tempfile
import socket

from core import Lab, demo, require, now

BASE=Path(__file__).resolve().parent
ORIGIN='http://127.0.0.1:8775'
ASSETS={'/':('terminal.html','text/html'),'/bridge.js':('bridge.js','text/javascript'),
        '/terminal.js':('terminal.js','text/javascript'),'/terminal.css':('terminal.css','text/css')}
MAX=32768


def parse(raw):
    def no_overrides(items):
        require(len(items)==len(dict(items)))
        return dict(items)
    obj=json.loads(raw.decode('utf-8'),object_pairs_hook=no_overrides,
                   parse_constant=lambda _: (_ for _ in ()).throw(ValueError('number')))
    require(type(obj) is dict)
    return obj


def packet(d):
    b=json.dumps(d,allow_nan=False,separators=(',',':')).encode()
    require(0<len(b)<=MAX)
    return struct.pack('=I',len(b))+b


def recv(f):
    prefix=f.read(4)
    if not prefix: return None
    size=struct.unpack('=I',prefix)[0]
    require(0<size<=MAX)
    raw=f.read(size)
    require(len(raw)==size)
    return parse(raw)


class Server(ThreadingHTTPServer):
    allow_reuse_address=(sys.platform!='win32')
    def server_bind(self):
        if sys.platform=='win32':
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        self.connection.settimeout(2)
    def reply(self,status,body=b'',mime='application/json'):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def local(self):
        return self.client_address[0]=='127.0.0.1' and self.headers.get_all('Host')==['127.0.0.1:8775']
    def do_GET(self):
        if not self.local() or self.path not in ASSETS:
            return self.reply(404)
        name,mime=ASSETS[self.path]
        self.reply(200,(BASE/'static'/name).read_bytes(),mime)
    def do_POST(self):
        owner=self.server.owner
        web=self.path in ('/web','/halt')
        if (not self.local() or self.path not in ('/next','/check','/abort','/finish','/stop','/web','/halt')
            or self.headers.get_all('Origin')!=([ORIGIN] if web else None)
            or (not web and 'Sec-Fetch-Site' in self.headers)
            or self.headers.get_content_type()!='application/json'
            or self.headers.get('Transfer-Encoding')
            or len(self.headers.get_all('Authorization',[]))!=1
            or not hmac.compare_digest(self.headers['Authorization'].encode('utf-8'),
                ('Bearer '+(owner.webkey if web else owner.padkey)).encode())):
            return self.reply(403)
        try:
            length=int(self.headers['Content-Length'])
            require(0<length<=MAX and len(self.headers.get_all('Content-Length'))==1)
            d=parse(self.rfile.read(length))
            lab=owner.lab
            with lab.lock:
                if self.path=='/web':
                    result=lab.web(d)
                elif self.path=='/halt':
                    result=lab.stop()
                else:
                    op=self.path[1:]
                    require(set(d)=={'check':{'lease'},'finish':{'lease','ticket'},'abort':{'lease'}}.get(op,set()))
                    result=lab.pad(op,d)
            self.reply(200,json.dumps(result,allow_nan=False).encode())
        except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
            self.reply(400)
        except (ConnectionError,TimeoutError):
            return


class Session:
    def __init__(self,folder,mode='C'):
        self.srv=Server(('127.0.0.1',8775),Handler)
        self.srv.owner=self
        self.lab=Lab(folder,mode)
        self.padkey=secrets.token_hex(32)
        self.webkey=secrets.token_hex(32)
        self.keyfile=Path(folder)/'pad.key'
        with tempfile.NamedTemporaryFile(mode='w',encoding='ascii',dir=folder,delete=False) as f:
            f.write(self.padkey)
        os.replace(f.name,self.keyfile)
        self.thread=threading.Thread(target=self.srv.serve_forever,kwargs={'poll_interval':0.05},daemon=True)
        self.thread.start()

    def close(self):
        with self.lab.lock: self.lab.stop()
        self.srv.shutdown()
        self.srv.server_close()
        if self.keyfile.is_file() and self.keyfile.read_text(encoding='ascii')==self.padkey:
            self.keyfile.unlink()
        with self.lab.lock: self.lab.db.close()

    def command(self, msg):
        require(msg.get('v')==1 and type(msg.get('request')) is int and msg['request']>0)
        op=msg.get('op')
        require(op in ('status','open','stop','intent') and set(msg)==({'v','op','request'} | ({'intent','sent'} if op=='intent' else set())))
        with self.lab.lock:
            response={'v':1,'request':msg['request'],'op':op}
            if op=='open':
                require(not self.lab.job and not self.lab.stopped,'BUSY')
                # A prior window cannot authenticate a new session.
                self.webkey=secrets.token_hex(32)
                self.lab.web_at=-1e15
                response['fragment']=self.webkey
            if op=='stop': self.lab.stop()
            if op=='intent': response['accepted']=self.lab.put(msg['intent'],msg['sent'])
            response['status']=self.lab.status()
            return response

    def native(self,reader,writer):
        last=0
        while True:
            m=recv(reader)
            if m is None: break
            require(type(m.get('request')) is int and m['request']==last+1)
            last+=1
            writer.write(packet(self.command(m)))
            writer.flush()


def main():
    if sys.platform!='win32':
        sys.exit('Use the local test suite on non-Windows systems.')
    import msvcrt
    folder=Path(os.environ['LOCALAPPDATA'])/'QuantDeskPAD'
    if sys.argv[1:]==['--direct']:
        require(sys.stdin.isatty() and sys.stdout.isatty())
        import webbrowser
        s=Session(folder,'B')
        try:
            webbrowser.get('windows-default').open_new_tab(ORIGIN+'/#'+s.webkey)
            print('Direct desktop polling exercise. Use only a dedicated mock browser. No real signals.')
            while True:
                cmd=input('status / demo / buy / stop > ').strip()
                with s.lab.lock:
                    if cmd=='stop': break
                    if cmd in ('demo','buy'):
                        s.lab.put(demo(side='SELL TO CLOSE' if cmd=='demo' else 'BUY TO OPEN'))
                    print(s.lab.status())
        finally: s.close()
    else:
        msvcrt.setmode(sys.stdin.fileno(),os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(),os.O_BINARY)
        expected=json.loads((BASE/'com.quantdesk.padlab.json').read_text(encoding='utf8'))['allowed_origins']
        require(len(sys.argv) in (2,3) and re.fullmatch('chrome-extension://[a-p]{32}/',sys.argv[1]) and
                expected==[sys.argv[1]] and (len(sys.argv)==2 or re.fullmatch(r'--parent-window=\d+',sys.argv[2])))
        s=Session(folder)
        try: s.native(sys.stdin.buffer,sys.stdout.buffer)
        finally: s.close()

if __name__=='__main__': main()
