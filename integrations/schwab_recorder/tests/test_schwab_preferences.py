"""Offline regression checks. No account credentials or live API calls required."""
from contextlib import redirect_stdout, redirect_stderr
import importlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schwab_depth_bridge as bridge
from schwab_liquidity import BridgeError


class NetworkFailure(Exception):
    pass


INFO = {
    'schwabClientCustomerId': 'fixture-customer', 'schwabClientCorrelId': 'fixture-correlation',
    'schwabClientChannel': 'fixture-channel', 'schwabClientFunctionId': 'fixture-function',
    'streamerSocketUrl': 'wss://streamer-api.schwab.com/ws',
}


def response(status=200, body=None, headers=None):
    return SimpleNamespace(status_code=status, json=Mock(return_value=body if body is not None else {'streamerInfo':[INFO]}),
                           headers=headers or {}, text='SENSITIVE response body')


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.requests = SimpleNamespace(get=Mock(), post=Mock(), RequestException=NetworkFailure)
        self.modules = patch.dict(sys.modules, {'requests': self.requests})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.tokens = SimpleNamespace(access_token=Mock(return_value='fixture-private-token'))
        self.stream = bridge.SchwabStream(self.tokens, None, bridge.SubscriptionSet(['SPY']))

    def test_valid_preferences_and_exact_request(self):
        self.requests.get.return_value = response()
        info, token = self.stream.preferences()
        self.assertEqual(info, INFO)
        self.assertEqual(token, 'fixture-private-token')
        args, kwargs = self.requests.get.call_args
        self.assertEqual(args, ('https://api.schwabapi.com/trader/v1/userPreference',))
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], (4,10))

    def test_401_refreshes_once_then_succeeds(self):
        self.requests.get.side_effect = [response(401), response()]
        self.tokens.access_token.side_effect = ['old-private-token','new-private-token']
        self.assertEqual(self.stream.preferences()[1], 'new-private-token')
        self.tokens.access_token.assert_called_with(rejected='old-private-token')
        self.assertEqual(self.requests.get.call_count, 2)

    def test_repeated_401_stops_and_has_safe_guidance(self):
        self.requests.get.return_value = response(401)
        with self.assertRaises(BridgeError) as caught:
            self.stream.preferences()
        self.assertIn('HTTP 401', str(caught.exception))
        self.assertIn('--authorize', str(caught.exception))
        self.assertEqual(self.requests.get.call_count, 2)
        self.assertNotIn('SENSITIVE', str(caught.exception))
        self.assertNotIn('fixture-private-token', str(caught.exception))

    def test_403_has_product_guidance_without_refresh_loop(self):
        self.requests.get.return_value = response(403)
        with self.assertRaises(BridgeError) as caught:
            self.stream.preferences()
        self.assertIn('HTTP 403', str(caught.exception))
        self.assertIn('Accounts and Trading Production', str(caught.exception))
        self.assertEqual(self.tokens.access_token.call_count, 1)
        self.assertEqual(self.requests.get.call_count, 1)
        self.assertGreaterEqual(caught.exception.retry_seconds, 60)
        self.assertNotIn('SENSITIVE', str(caught.exception))

    def test_rate_limit_honors_safe_retry_header(self):
        for header, expected in [('120',120),('999999',3600),('-10',60),('malformed',60)]:
            self.requests.get.return_value = response(429, headers={'Retry-After':header})
            with self.assertRaises(BridgeError) as caught:
                self.stream.preferences()
            self.assertEqual(caught.exception.retry_seconds, expected)
            self.assertIn('HTTP 429', str(caught.exception))

    def test_provider_outage_and_unexpected_status(self):
        for status, text in [(503,'Schwab service unavailable'),(302,'Unexpected preferences response')]:
            self.requests.get.return_value = response(status)
            with self.assertRaises(BridgeError) as caught:
                self.stream.preferences()
            self.assertIn(text, str(caught.exception))
            self.assertNotIn('SENSITIVE', str(caught.exception))

    def test_malformed_streamer_info(self):
        for body in [{},{'streamerInfo':[]},{'streamerInfo':[None]},
                     {'streamerInfo':[{**INFO,'streamerSocketUrl':'wss://schwab.com.evil.example/ws'}]},
                     {'streamerInfo':[{**INFO,'schwabClientChannel':''}]}]:
            self.requests.get.return_value = response(body=body)
            with self.assertRaises(BridgeError) as caught:
                self.stream.preferences()
            self.assertIn('HTTP 200', str(caught.exception))
            self.assertNotIn('fixture-customer', str(caught.exception))
        self.requests.get.return_value.json.side_effect = ValueError('SENSITIVE body')
        with self.assertRaises(BridgeError):
            self.stream.preferences()

    def test_network_error_is_sanitized(self):
        self.requests.get.side_effect = NetworkFailure('SENSITIVE URL and headers')
        with self.assertRaises(BridgeError) as caught:
            self.stream.preferences()
        self.assertIn('network/TLS', str(caught.exception))
        self.assertNotIn('SENSITIVE', str(caught.exception))

    def test_run_honors_cooldown_and_exposes_only_safe_message(self):
        error=BridgeError('Schwab userPreference HTTP 429. Rate limited.',120)
        self.stream.connect=Mock(side_effect=error)
        self.stream.store=SimpleNamespace(gap=Mock())
        self.stream.stopped=Mock()
        self.stream.stopped.is_set.side_effect=[False,True]
        output=io.StringIO()
        with redirect_stdout(output): self.stream.run()
        self.stream.stopped.wait.assert_called_once_with(120)
        self.stream.store.gap.assert_called_once_with(str(error))
        self.assertIn('HTTP 429',output.getvalue())

    def test_check_does_not_open_server_or_create_liquidity_db(self):
        fake_auth=SimpleNamespace(SchwabTokens=SimpleNamespace(from_config=Mock(return_value=self.tokens)))
        dotenv=SimpleNamespace(load_dotenv=Mock())
        for result in [response(),response(403)]:
            self.requests.get.return_value=result
            output, errors=io.StringIO(),io.StringIO()
            with tempfile.TemporaryDirectory() as temp, patch.object(bridge,'ROOT',Path(temp)), \
                 patch.dict(sys.modules, {'dotenv':dotenv,'schwab_dom_auth':fake_auth}), \
                 patch.object(sys,'argv',['schwab_depth_bridge.py','--check','--symbols','SPY']), \
                 patch.object(bridge,'ThreadingHTTPServer') as server, \
                 redirect_stdout(output), redirect_stderr(errors):
                if result.status_code==200:
                    bridge.main()
                    self.assertIn('PASS', output.getvalue())
                    self.assertIn('does not verify depth', output.getvalue())
                else:
                    with self.assertRaises(SystemExit) as caught: bridge.main()
                    self.assertEqual(caught.exception.code,2)
                    self.assertIn('HTTP 403',errors.getvalue())
                server.assert_not_called()
                self.assertFalse((Path(temp)/'monitor_data').exists())
                self.assertNotIn('fixture-private-token',output.getvalue()+errors.getvalue())


class OAuthErrorTests(unittest.TestCase):
    def setUp(self):
        self.requests=SimpleNamespace(post=Mock(), RequestException=NetworkFailure)
        class DatabaseError(Exception): pass
        class UndefinedTable(DatabaseError): pass
        self.psycopg=SimpleNamespace(Error=DatabaseError,errors=SimpleNamespace(UndefinedTable=UndefinedTable))
        with patch.dict(sys.modules,{'requests':self.requests,'psycopg':self.psycopg}):
            sys.modules.pop('schwab_dom_auth',None)
            self.auth=importlib.import_module('schwab_dom_auth')
        self.addCleanup(lambda:sys.modules.pop('schwab_dom_auth',None))

    def test_missing_token_store_preserves_action_and_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            tokens=self.auth.SchwabTokens('fixture-app','fixture-secret',path=Path(temp)/'missing.db')
            with self.assertRaises(BridgeError) as caught: tokens.access_token()
        self.assertIn('AUTH REQUIRED',str(caught.exception))
        self.assertIn('--authorize',str(caught.exception))
        self.assertEqual(caught.exception.retry_seconds,30)

    def test_rejected_and_invalid_grants_keep_safe_message(self):
        tokens=self.auth.SchwabTokens('fixture-app','fixture-secret')
        for status in [400,401,403,503]:
            self.requests.post.return_value=response(status)
            with self.assertRaises(BridgeError) as caught: tokens._exchange({'grant_type':'fixture'})
            self.assertIsInstance(caught.exception.retry_seconds,int)
            self.assertNotIn('SENSITIVE',str(caught.exception))
            self.assertNotIn('fixture-secret',str(caught.exception))
            self.assertIn('AUTH',str(caught.exception))
        self.requests.post.return_value=response(200,body={'access_token':'fixture-private-token'})
        with self.assertRaises(BridgeError) as caught: tokens._exchange({})
        self.assertIn('AUTH RESPONSE',str(caught.exception))

    def test_unreadable_saved_authorization_prompts_reauthorization(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'tokens.db'
            original=self.auth.SchwabTokens('fixture-app','old-fixture-secret',path=path)
            with original._db(initialize=True) as db:
                original._query(db, 'INSERT INTO qd_schwab_oauth (app,ciphertext) VALUES (?,?)', original._key, 'invalid-fernet-ciphertext')
            changed=self.auth.SchwabTokens('fixture-app','new-fixture-secret',path=path)
            with self.assertRaises(BridgeError) as caught: changed.access_token()
            self.assertIn('does not match the app secret',str(caught.exception))
            self.assertIn('--authorize',str(caught.exception))
            self.requests.post.assert_not_called()


if __name__=='__main__':
    unittest.main()
