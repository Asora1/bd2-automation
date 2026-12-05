import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse

try:
    import webshop_auth as auth
except ImportError:
    auth = None


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(auth, '需要实现自动刷新模块')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / '.webshop-auth.json'
        self.patch = patch('webshop_auth.AUTH_FILE', self.state)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def fixtures(self):
        return [
            {'projectId': 'browndust2-839cf', 'apiKey': 'public-test-project-key'},
            {'id_token': 'firebase-id', 'refresh_token': 'rotated-secret', 'user_id': 'uid-1'},
            {'users': [{'localId': 'uid-1', 'providerUserInfo': [
                {'providerId': 'google.com', 'rawId': 'google-1'}]}]},
            {'result_code': '000', 'value': 'neon-secret'},
            {'code': 'SUCCESS', 'data': {'accessToken': 'webshop-secret'}},
        ]

    def perform(self, responses):
        requests = []
        def open_request(request, timeout):
            requests.append(request)
            response = responses[len(requests) - 1]
            if isinstance(response, Exception):
                raise response
            return contextlib.closing(io.BytesIO(json.dumps(response).encode()))
        with patch('webshop_auth.urllib.request.urlopen', side_effect=open_request):
            token = auth.refresh_login()
        return token, requests

    def test_refreshes_all_layers_and_persists_rotation(self):
        auth.save_refresh_token('initial-secret')
        token, requests = self.perform(self.fixtures())
        self.assertEqual(token, 'webshop-secret')
        self.assertEqual(requests[0].get_method(), 'GET')
        self.assertEqual(requests[0].full_url, 'https://signin.browndust2.global/__/firebase/init.json')
        self.assertIsNone(requests[0].data)
        self.assertEqual(urllib.parse.parse_qs(requests[1].data.decode()),
                         {'grant_type': ['refresh_token'], 'refresh_token': ['initial-secret']})
        self.assertEqual(requests[1].full_url, 'https://securetoken.googleapis.com/v1/token?key=public-test-project-key')
        self.assertEqual(requests[2].full_url, 'https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=public-test-project-key')
        self.assertEqual(requests[3].full_url, 'https://www.neonapi.com/api/accounts/v3/weblogin/account')
        neon = json.loads(requests[3].data)
        self.assertEqual(neon['provider_user_jwt'], 'firebase-id')
        self.assertEqual(neon['provider_user_srl'], 'uid-1')
        self.assertEqual(neon['provider_sns_srl'], 'google-1')
        self.assertEqual(neon['app_id'], '5063')
        self.assertEqual(json.loads(requests[4].data), {'token': 'neon-secret', 'nationCode': ''})
        state = json.loads(self.state.read_text())
        self.assertEqual(state['refresh_token'], 'rotated-secret')
        self.assertEqual(state['user_id'], 'uid-1')
        if os.name != 'nt':
            self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertTrue(auth.can_use_token('webshop-secret'))
        self.assertFalse(auth.can_use_token('different-account-token'))

    def test_rotation_survives_later_failure(self):
        auth.save_refresh_token('initial-secret')
        responses = self.fixtures()
        responses[3] = {'result_code': '999', 'value': 'neon-secret'}
        with self.assertRaises(auth.AuthError) as caught:
            self.perform(responses)
        self.assertNotIn('neon-secret', str(caught.exception))
        self.assertEqual(json.loads(self.state.read_text())['refresh_token'], 'rotated-secret')

    def test_rejects_different_firebase_account(self):
        auth.save_refresh_token('initial-secret')
        state = json.loads(self.state.read_text())
        state['user_id'] = 'expected-user'
        self.state.write_text(json.dumps(state))
        with self.assertRaises(auth.AuthError):
            self.perform(self.fixtures())
        self.assertEqual(json.loads(self.state.read_text())['user_id'], 'expected-user')

    def test_rejects_missing_google_provider(self):
        auth.save_refresh_token('initial-secret')
        responses = self.fixtures()
        responses[2]['users'][0]['providerUserInfo'] = []
        with self.assertRaises(auth.AuthError):
            self.perform(responses)

    def test_http_error_never_exposes_response_or_secret(self):
        auth.save_refresh_token('initial-secret')
        error = urllib.error.HTTPError('https://example.test', 400, 'Bad request', {},
            io.BytesIO(b'{"error":{"message":"INVALID_REFRESH_TOKEN initial-secret"}}'))
        with self.assertRaises(auth.AuthError) as caught:
            self.perform([self.fixtures()[0], error])
        self.assertNotIn('initial-secret', str(caught.exception))
        self.assertTrue(caught.exception.reauth)

    def test_does_not_overwrite_credentials_with_bad_input(self):
        auth.save_refresh_token('initial-secret')
        for bad in ('', 'two words', 'a\nb'):
            with self.assertRaises(ValueError):
                auth.save_refresh_token(bad)
        self.assertEqual(json.loads(self.state.read_text())['refresh_token'], 'initial-secret')

    def test_rejects_malformed_success_and_preserves_credential(self):
        for response in ([], {'id_token': ''}, {'id_token': 'id', 'refresh_token': ''}):
            auth.save_refresh_token('initial-secret')
            with self.assertRaises(auth.AuthError):
                self.perform([self.fixtures()[0], response])
            self.assertEqual(json.loads(self.state.read_text())['refresh_token'], 'initial-secret')

    def test_missing_credential_is_clear_error(self):
        self.assertFalse(auth.is_configured())
        with self.assertRaises(auth.AuthError):
            auth.refresh_login()

    def test_rejects_public_config_from_different_project(self):
        auth.save_refresh_token('initial-secret')
        with self.assertRaises(auth.AuthError):
            self.perform([{'projectId': 'unexpected-project', 'apiKey': 'public-test-project-key'}])
        self.assertEqual(json.loads(self.state.read_text())['refresh_token'], 'initial-secret')

    def test_missing_public_config_key_fails_without_changing_credentials(self):
        auth.save_refresh_token('initial-secret')
        with self.assertRaises(auth.AuthError):
            self.perform([{'projectId': 'browndust2-839cf'}])
        self.assertEqual(json.loads(self.state.read_text())['refresh_token'], 'initial-secret')


if __name__ == '__main__':
    unittest.main()
