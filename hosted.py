"""Gunicorn entry point. Build check never provisions a run."""
import os
from hosted52 import launch
if __name__=='__main__':
    from hosted52 import C
    offline=launch({})
    for path,expected in [('/healthz','200 OK'),(C.PATH,'503 Service Unavailable'),('/orders','503 Service Unavailable')]:
        codes=[]
        offline(dict(PATH_INFO=path,REQUEST_METHOD='GET'),lambda code,headers:codes.append(code))
        if codes!=[expected]:raise RuntimeError('offline check')
    print('R52_DISABLED_CHECK_PASS')
else:
    app=launch(os.environ)
    print('R52_CAPTURE_DISABLED' if app.config is None else 'R52_WINDOW_CONFIGURED',flush=True)
