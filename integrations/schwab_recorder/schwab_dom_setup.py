"""Private Schwab consent handoff using Quant Desk's existing encrypted token format."""
import os
from getpass import getpass
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from dotenv import dotenv_values, set_key
from schwab_dom_auth import SchwabTokens
from schwab_liquidity import BridgeError

ENV=Path(os.getenv('QD_CONFIG_FILE') or Path(__file__).resolve().parent/'.env')


def parts(url):
    p=urlsplit(url)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.fragment:
        raise BridgeError('Use the exact registered HTTPS callback URL.')
    return (p.hostname,p.port or 443,p.path or '/'),parse_qs(p.query,keep_blank_values=True)


def callback_code(redirect,registered,state):
    expected,fixed=parts(registered)
    actual,params=parts(redirect)
    if actual!=expected or any(params.get(k)!=v for k,v in fixed.items()):
        raise BridgeError('The callback differs from the registered address.')
    returned=params.get('state',[])
    code=params.get('code',[])
    if len(returned)!=1 or not secrets.compare_digest(returned[0].encode(),state.encode()) or len(code)!=1 or not code[0] or params.get('error'):
        raise BridgeError('The callback does not match this authorization attempt.')
    return code[0]


def authorize(local_only=False):
    local=dotenv_values(ENV)
    def config(key):
        if local_only and key=='QD_TOKEN_STORE':return 'local'
        if local_only and key in ('SCHWAB_TOKEN_DSN','SCHWAB_TOKEN_PATH'):return ''
        return (os.getenv(key) or local.get(key) or '').strip()
    def save(key,value):
        if not value or any(c in value for c in '\r\n\0'):
            raise BridgeError('A required value is missing or invalid.')
        fd=os.open(ENV,os.O_CREAT|os.O_WRONLY,0o600)
        os.close(fd)
        if os.name=='posix':
            ENV.chmod(0o600)
        set_key(str(ENV),key,value)
        local[key]=value
    for name,label in [('SCHWAB_CLIENT_ID','Schwab App Key'),('SCHWAB_CLIENT_SECRET','Schwab App Secret')]:
        if not config(name):
            save(name,getpass(label+' (hidden): ').strip())
    if local_only:
        save('QD_TOKEN_STORE','local')
        callback=input('Exact HTTPS loopback callback registered for this Schwab app (for example https://127.0.0.1): ').strip()
        if urlsplit(callback).hostname not in ('127.0.0.1','localhost','::1'):
            raise BridgeError('New-PC setup needs a registered loopback callback. Add one in the Schwab developer portal first.')
    else:
        callback=config('SCHWAB_CALLBACK_URL') or input('Registered HTTPS callback URL: ').strip()
    _,params=parts(callback)
    if set(params)&{'state','code','error'}:
        raise BridgeError('Enter the registered callback address before authorization.')
    if local_only or not config('SCHWAB_CALLBACK_URL'):
        save('SCHWAB_CALLBACK_URL',callback)
    tokens=SchwabTokens.from_config(config)
    tokens.prepare()
    state=secrets.token_urlsafe(32)
    url='https://api.schwabapi.com/v1/oauth/authorize?'+urlencode({
        'client_id':tokens.client_id,'redirect_uri':callback,'response_type':'code','state':state})
    print('Approve your Schwab app. Copy the entire address from the browser after the redirect.')
    if not webbrowser.open(url):
        print('Open in your private browser: '+url)
    redirect=getpass('Paste the complete redirect address (hidden): ').strip()
    tokens.authorize(callback_code(redirect,callback,state),callback)
    print('Schwab authorization saved in this PC’s local token store.' if local_only else 'Schwab authorization saved in the configured private token store.')
