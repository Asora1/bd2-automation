import contextlib
import io
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

import signin


class RefreshIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(signin, 'webshop_auth'), '需要接入自动刷新')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name, value in [('signin.TOKEN_FILE', Path(self.temp.name) / '.token'),
                            ('signin.webshop_auth.AUTH_FILE', Path(self.temp.name) / '.auth')]:
            p = patch(name, value)
            p.start()
            self.addCleanup(p.stop)

    def responses(self, responses):
        requests = []
        def request(req, timeout):
            requests.append(req)
            response = responses[len(requests) - 1]
            if isinstance(response, Exception):
                raise response
            return contextlib.closing(io.BytesIO(json.dumps(response).encode()))
        return patch('signin.urllib.request.urlopen', side_effect=request), requests

    def unauthorized(self):
        return urllib.error.HTTPError('https://example.test', 401, 'Unauthorized', {}, io.BytesIO(b'secret'))

    def configured_old_token(self):
        signin.webshop_auth.save_refresh_token('refresh-secret')
        path = signin.webshop_auth.AUTH_FILE
        state = json.loads(path.read_text())
        state['token_sha256'] = hashlib.sha256(b'old-secret').hexdigest()
        path.write_text(json.dumps(state))

    def test_expired_token_refreshes_and_retries_once(self):
        self.configured_old_token()
        network, requests = self.responses([self.unauthorized(), {'data': {'success': True}}])
        with network, patch('signin.webshop_auth.refresh_login', return_value='new-secret') as refresh:
            result = signin.run_all('old-secret', daily_only=True)
        self.assertTrue(result['success'])
        self.assertEqual(requests[1].get_header('Authorization'), 'Bearer new-secret')
        self.assertEqual(signin.TOKEN_FILE.read_text(), 'new-secret')
        self.assertEqual(refresh.call_count, 1)

    def test_second_unauthorized_is_not_an_infinite_refresh_loop(self):
        self.configured_old_token()
        network, requests = self.responses([self.unauthorized(), self.unauthorized()])
        with network, patch('signin.webshop_auth.refresh_login', return_value='new-secret') as refresh:
            result = signin.run_all('old-secret', daily_only=True)
        self.assertFalse(result['success'])
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(len(requests), 2)

    def test_network_failure_does_not_trigger_login(self):
        self.configured_old_token()
        network, _ = self.responses([urllib.error.URLError('offline')])
        with network, patch('signin.webshop_auth.refresh_login') as refresh:
            result = signin.run_all('old-secret', daily_only=True)
        self.assertFalse(result['success'])
        refresh.assert_not_called()

    def test_can_bootstrap_without_old_webshop_token(self):
        signin.webshop_auth.save_refresh_token('refresh-secret')
        network, _ = self.responses([{'data': {'success': True}}])
        with network, patch('signin.webshop_auth.refresh_login', return_value='new-secret'):
            result = signin.run_all(None, daily_only=True)
        self.assertTrue(result['success'])

    def test_refresh_failure_is_reported_without_overwriting_old_token(self):
        signin.save_token('old-secret')
        self.configured_old_token()
        network, _ = self.responses([self.unauthorized()])
        with network, patch('signin.webshop_auth.refresh_login',
                            side_effect=signin.webshop_auth.AuthError('刷新授权失效', reauth=True)):
            result = signin.run_all('old-secret', daily_only=True)
        self.assertFalse(result['success'])
        self.assertIn('刷新授权失效', signin.format_output(result))
        self.assertEqual(signin.TOKEN_FILE.read_text(), 'old-secret')

    def test_refresh_only_cli_saves_token_without_claiming_rewards(self):
        with patch('signin.webshop_auth.refresh_login', return_value='new-secret'), \
             patch('signin._run_all', side_effect=AssertionError('must not sign in')), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(signin.main(['--refresh-login']), 0)
        self.assertEqual(signin.TOKEN_FILE.read_text(), 'new-secret')

    def test_new_import_never_claims_rewards_using_previous_accounts_token(self):
        signin.webshop_auth.save_refresh_token('new-account-refresh')
        network, requests = self.responses([{'data': {'success': True}}])
        with network, patch('signin.webshop_auth.refresh_login', return_value='new-account-token'):
            result = signin.run_all('valid-previous-account-token', daily_only=True)
        self.assertTrue(result['success'])
        self.assertEqual(requests[0].get_header('Authorization'), 'Bearer new-account-token')


if __name__ == '__main__':
    unittest.main()
