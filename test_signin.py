import contextlib
import io
import http.client
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

try:
    import signin
except ImportError:
    signin = None


class SigninTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(signin, '需要实现签到模块 signin.py')
        config = patch('signin.webshop_auth.is_configured', return_value=False)
        config.start()
        self.addCleanup(config.stop)

    def run_responses(self, responses, **kwargs):
        requests = []
        def open_request(request, timeout):
            requests.append(request)
            response = responses[len(requests) - 1]
            if isinstance(response, Exception):
                raise response
            return contextlib.closing(io.BytesIO(json.dumps(response).encode()))
        with patch('signin.urllib.request.urlopen', side_effect=open_request):
            result = signin.run_all('test-secret', **kwargs)
        return result, requests

    def test_daily_weekly_and_event_rewards(self):
        result, requests = self.run_responses([
            {'data': {'success': True}},
            {'data': {'success': False, 'errorType': 3, 'errorMsg': 'Already attendance'}},
            {'data': {'success': True, 'scheduleInfo': {'eventScheduleId': 13,
                'rewardInfoList': [{'day': 1}, {'day': 2}]}}},
            {'data': {'success': True, 'attendanceCount': 0, 'isLastAttendance': False}},
            {'data': {'success': True}},
        ])
        self.assertTrue(result['success'])
        self.assertEqual([r['status'] for r in result['results']], ['success', 'already', 'success'])
        self.assertEqual([json.loads(r.data) for r in requests if r.data],
                         [{'type': 0}, {'type': 1}, {'eventScheduleId': 13}])
        self.assertEqual([r.full_url.split('.cloud')[1] for r in requests],
            ['/api/user/attend', '/api/user/attend', '/api/event/event-info',
             '/api/event/event-user-info', '/api/event/attend-reward'])
        self.assertEqual(requests[0].get_header('Authorization'), 'Bearer test-secret')
        self.assertIsNone(requests[2].get_header('Authorization'))

    def test_auth_failure_stops_requests_and_hides_server_body(self):
        error = urllib.error.HTTPError('https://example.test', 401, 'Unauthorized', {},
                                       io.BytesIO(b'test-secret'))
        result, requests = self.run_responses([error])
        self.assertFalse(result['success'])
        self.assertEqual(len(requests), 1)
        self.assertEqual(result['results'][0]['status'], 'auth_error')
        self.assertNotIn('test-secret', json.dumps(result))

    def test_invalid_daily_does_not_prevent_weekly(self):
        for bad in ({'data': None}, [], {'data': {'success': 'false'}},
                    {'data': {'success': False, 'errorType': 0}},
                    {'data': {'success': False, 'errorMsg': 'test-secret'}}):
            with self.subTest(bad=bad):
                result, requests = self.run_responses([bad, {'data': {'success': True}}], skip_event=True)
                self.assertFalse(result['success'])
                self.assertEqual(result['results'][1]['status'], 'success')
                self.assertNotIn('test-secret', json.dumps(result))

    def test_event_status_failure_is_not_treated_as_completed(self):
        result, _ = self.run_responses([
            {'data': {'success': True}}, {'data': {'success': True}},
            {'data': {'scheduleInfo': {'eventScheduleId': 13, 'rewardInfoList': [{'day': 1}]}}},
            {'data': None},
        ])
        self.assertFalse(result['success'])
        self.assertEqual(result['results'][-1]['status'], 'error')

    def test_no_event_and_already_attended_are_success(self):
        for public, user, expected in [
            ({'scheduleInfo': None}, None, 'skipped'),
            ({'scheduleInfo': {'eventScheduleId': 0}}, None, 'skipped'),
            ({'scheduleInfo': {'eventScheduleId': 13, 'rewardInfoList': [{'day': 1}]}},
             {'success': True, 'attendanceCount': 1, 'isLastAttendance': False}, 'already'),
            ({'scheduleInfo': {'eventScheduleId': 13, 'rewardInfoList': [{'day': 1}, {'day': 2}]}},
             {'success': True, 'attendanceCount': 1, 'isLastAttendance': True}, 'already'),
        ]:
            responses = [{'data': {'success': True}}, {'data': {'success': True}}, {'data': public}]
            if user is not None:
                responses.append({'data': user})
            result, requests = self.run_responses(responses)
            self.assertTrue(result['success'])
            self.assertEqual(result['results'][-1]['status'], expected)
            self.assertEqual(len(requests), len(responses))

    def test_bad_public_response_is_failure_not_no_event(self):
        result, _ = self.run_responses([
            {'data': {'success': True}}, {'data': {'success': True}}, {'data': {}},
        ])
        self.assertFalse(result['success'])

    def test_network_and_json_errors_fail_cleanly(self):
        for error in (urllib.error.URLError('unavailable'), ValueError('invalid JSON')):
            result, _ = self.run_responses([error], daily_only=True)
            self.assertFalse(result['success'])

    def test_truncated_daily_response_still_attempts_weekly(self):
        result, requests = self.run_responses([
            http.client.IncompleteRead(b'test-secret', 50),
            {'data': {'success': True}},
        ], skip_event=True)
        self.assertFalse(result['success'])
        self.assertEqual([r['status'] for r in result['results']], ['error', 'success'])
        self.assertEqual(len(requests), 2)
        self.assertNotIn('test-secret', json.dumps(result))

    def test_token_is_private_and_environment_takes_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.token'
            with patch('signin.TOKEN_FILE', path), patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(signin.load_token())
                signin.save_token('  file-token  ')
                self.assertEqual(signin.load_token(), 'file-token')
                if os.name != 'nt':
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    signin.save_token('   ')
                self.assertEqual(signin.load_token(), 'file-token')
                with patch.dict(os.environ, {'BD2_WEBSHOP_TOKEN': 'env-token'}):
                    self.assertEqual(signin.load_token(), 'env-token')


if __name__ == '__main__':
    unittest.main()
