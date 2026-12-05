"""Offline checks for paired futures quotes, recorded depth and chart-image transport."""
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chart_reader import analyze
from schwab_depth_bridge import DepthHandler
from schwab_es_map import ESMap, paired_basis


class ChartMapTests(unittest.TestCase):
    def test_basis_requires_recent_matched_realtime_quotes(self):
        now=time.time()
        quotes={key:{'realtime':True,'quote':{'lastPrice':price,'tradeTime':now*1000}}
                for key,price in [('$SPX',7350),('/ES',7362.25)]}
        self.assertEqual(paired_basis(quotes,now)['points'],12.25)
        quotes['$SPX']['quote']['tradeTime']-=11000
        self.assertIsNone(paired_basis(quotes,now))
        quotes['/ES']['realtime']=False
        self.assertIsNone(paired_basis(quotes,now))
        quotes['/ES']['realtime']=True
        self.assertIsNone(paired_basis(quotes,now+50))

    def test_current_contract_shares_and_prints_are_separate(self):
        now=int(time.time())
        source=ESMap(None,':memory:')
        source.current_basis=lambda:None
        base={'key':'/ES','1':7350,'2':7350.25,'3':7350,'4':25,'5':50,'8':100,'9':1,
              '10':now*1000,'11':now*1000,'34':'/ESZ26'}
        source.update(base,now)
        source.update({'key':'/ES','3':7350.25,'8':103,'9':3,'10':(now+1)*1000,'11':(now+1)*1000},now+1)
        data=source.view('ES1!',now-1,now+10)
        self.assertEqual(data['latest']['bids'],[[7350,25]])
        self.assertEqual(data['prints'][0]['side'],'buy')
        self.assertEqual(data['prints'][0]['size'],3)
        self.assertTrue(any(s['reason']=='price reached' for s in data['segments']))
        self.assertEqual(source.view('ESH2027',now-1,now+10)['segments'],[])
        source.update({**base,'34':'/ESH27','1':7400,'2':7400.25,'10':(now+2)*1000},now+2)
        self.assertFalse(any(s['price']<7400 for s in source.view('ES1!',now-1,now+10)['segments']))

    def test_local_endpoint_checks_origin_and_preserves_question(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),DepthHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ,{'OPENAI_EXTENSION_ID':'a'*32}), patch('schwab_depth_bridge.analyze',return_value=(200,{'answer':'fixture'})) as perform:
                for origin,status in [('https://example.org',403),('chrome-extension://'+'b'*32,403),
                                      ('chrome-extension://'+'a'*32,200)]:
                    conn=http.client.HTTPConnection('127.0.0.1',server.server_port)
                    body={'question':'What is visible?','image':'preview'}
                    conn.request('POST','/v2/chart-reader',json.dumps(body),{'Origin':origin,'Content-Type':'application/json'})
                    response=conn.getresponse()
                    self.assertEqual(response.status,status)
                    response.read()
                    conn.close()
                perform.assert_called_once_with(body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_openai_receives_reviewed_image_only_on_valid_request(self):
        post=Mock(return_value=SimpleNamespace(status_code=200,json=lambda:{'output':[{'content':[{'type':'output_text','text':'fixture analysis'}]}]}))
        fake=SimpleNamespace(post=post,RequestException=OSError)
        with patch.dict(sys.modules,{'requests':fake}),patch.dict(os.environ,{'OPENAI_API_KEY':'fixture'}):
            self.assertEqual(analyze({'image':'bad','question':'Read this'})[0],400)
            post.assert_not_called()
            image='data:image/jpeg;base64,/9j/'
            self.assertEqual(analyze({'image':image,'question':'Read this'}),(200,{'answer':'fixture analysis'}))
            args=post.call_args.kwargs['json']
            self.assertFalse(args['store'])
            self.assertEqual(args['input'][0]['content'][1]['image_url'],image)


class PlanTicketTests(unittest.TestCase):
    def test_only_one_send_and_one_analysis_even_when_polled(self):
        from chart_reader import PlanJobs
        jobs = PlanJobs()
        finish = threading.Event()
        def run(_payload):
            finish.wait(2)
            return 200, {'answer': 'fixture'}
        with patch('chart_reader.analyze', side_effect=run) as perform:
            status, first = jobs.start({'image':'fixture', 'question':'What changed?'})
            ticket = first['ticket']
            self.assertEqual(status, 202)
            self.assertEqual(jobs.start({})[0], 429)
            self.assertEqual(jobs.result(ticket), (202, {'pending':True}))
            self.assertEqual(jobs.result('b'*32)[0], 404)
            finish.set()
            deadline = time.monotonic()+2
            while jobs.result(ticket)[0]==202 and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(jobs.result(ticket), (200, {'answer':'fixture'}))
            perform.assert_called_once()
            jobs.expire(ticket)
            self.assertEqual(jobs.result(ticket)[0], 404)
