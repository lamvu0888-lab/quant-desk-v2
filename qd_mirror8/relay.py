"""Quant Desk blind relay. One paper publisher, one passive reader. No storage."""
from hashlib import sha256
from hmac import compare_digest
import os, re, threading, logging
from websockets.sync.server import serve

def router(digests,host,port):
    assert set(digests)=={'/publish','/observe'}
    if len(set(digests.values()))!=2 or not all(re.fullmatch('[0-9a-f]{64}',s) for s in digests.values()):
        raise ValueError('role configuration')
    peers={}
    lock=threading.Lock()
    def request(ws,req):
        if req.path=='/healthz':
            return ws.respond(200,'ok\n')
        if req.path in digests and 'Origin' not in req.headers:
            headers=req.headers.get_all('Authorization')
            if len(headers)==1 and re.fullmatch('Bearer [0-9a-f]{64}',headers[0]):
                if compare_digest(sha256(headers[0][7:].encode()).hexdigest(),digests[req.path]):
                    return None
        return ws.respond(403,'denied\n')
    def handle(ws):
        role=ws.request.path
        with lock:
            if role in peers or (role=='/observe' and '/publish' not in peers):
                ws.close(1008,'unavailable')
                return
            ws.send('QD8')
            peers[role]=ws
        try:
            for packet in ws:
                if role!='/publish' or not isinstance(packet,bytes) or not 92<=len(packet)<=524288:
                    ws.close(1008)
                    break
                with lock:dest=peers.get('/observe')
                if dest:
                    try:dest.send(packet)
                    except Exception:dest.close()
        except Exception:pass
        finally:
            with lock:
                if peers.get(role) is ws:del peers[role]
                dest=peers.get('/observe') if role=='/publish' else None
            if dest:dest.close(1011)
    return serve(handle,host,port,process_request=request,compression=None,origins=[None],
                 max_size=524288,max_queue=8,open_timeout=5,close_timeout=1,ping_interval=12,ping_timeout=10,server_header=None)

if __name__=='__main__':
    logging.getLogger('websockets').setLevel(logging.CRITICAL)
    with router({'/publish':os.environ['QD8_PUBLISH_HASH'],'/observe':os.environ['QD8_READ_HASH']},
                '0.0.0.0',int(os.environ['PORT'])) as server:
        print('QD8 relay listening',flush=True)
        server.serve_forever()
