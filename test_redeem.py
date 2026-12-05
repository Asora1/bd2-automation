import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import auto_redeem
import redeem


class RedemptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.history = Path(temp.name) / 'redeem_history.json'
        patcher = patch('auto_redeem.HISTORY_FILE', self.history)
        patcher.start()
        self.addCleanup(patcher.stop)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_account_switch_keeps_independent_success_history(self):
        self.history.write_text(json.dumps({'_meta': {'nickname': 'account-A'},
            'TESTCODE': {'status': 'success', 'error': ''}}))
        with patch('auto_redeem.fetch_codes', return_value=[{'code': 'TESTCODE'}]), \
             patch('auto_redeem.redeem_code', return_value={'success': True}) as api, \
             patch('auto_redeem.time.sleep'):
            auto_redeem.process_codes('account-B')
            self.assertEqual(api.call_args.args, ('account-B', 'TESTCODE'))
            api.reset_mock()
            auto_redeem.process_codes('account-A')
            api.assert_not_called()

    def test_non_boolean_success_is_not_saved_as_success(self):
        with patch('auto_redeem.fetch_codes', return_value=[{'code': 'TESTCODE'}]), \
             patch('auto_redeem.redeem_code', return_value={'success': 'false', 'error': 'TemporaryFailure'}), \
             patch('auto_redeem.time.sleep'):
            self.assertFalse(auto_redeem.process_codes('account-A'))
        self.assertEqual(json.loads(self.history.read_text())['TESTCODE']['status'], 'retry')

    def test_retryable_failure_reaches_process_cycle_exit_status(self):
        with patch('auto_redeem.fetch_codes', return_value=[{'code': 'TESTCODE'}]), \
             patch('auto_redeem.redeem_code', return_value={'success': False, 'error': 'ClaimRewardsFailed'}), \
             patch('auto_redeem.time.sleep'):
            self.assertFalse(auto_redeem.process_cycle('account-A', skip_signin=True))

    def test_malformed_history_stops_before_redemption(self):
        for data in ([], {'_meta': {'nickname': 'account-A'}, 'TESTCODE': None}):
            self.history.write_text(json.dumps(data))
            with patch('auto_redeem.redeem_code') as api, self.assertRaises(RuntimeError):
                auto_redeem.process_codes('account-A')
            api.assert_not_called()

    def test_redeem_all_treats_string_success_as_failure(self):
        with patch('redeem.redeem_code', return_value={'success': 'false', 'error': 'TemporaryFailure'}):
            result = redeem.redeem_all('account-A', [{'code': 'TESTCODE'}])
        self.assertFalse(result[0]['success'])

    def test_cli_reports_failed_redemption_with_nonzero_exit(self):
        with patch('sys.argv', ['redeem.py', '--nickname', 'account-A', '--code', 'TESTCODE']), \
             patch('redeem.redeem_code', return_value={'success': False, 'error': 'ClaimRewardsFailed'}):
            self.assertEqual(redeem.main(), 1)

    def test_non_object_http_response_is_a_retryable_failure(self):
        for response in ([], None, 'not-an-object'):
            with patch('redeem.urllib.request.urlopen', return_value=contextlib.closing(
                io.BytesIO(json.dumps(response).encode()))):
                result = redeem.redeem_code('account-A', 'TESTCODE')
            self.assertEqual(result['success'], False)
            self.assertEqual(result['error'], 'InvalidResponse')

    def test_concurrent_runs_share_one_history_transaction(self):
        marker = self.history.with_name('attempts')
        script = '''
import sys, time
from pathlib import Path
import auto_redeem
auto_redeem.HISTORY_FILE = Path(sys.argv[1])
auto_redeem.fetch_codes = lambda: [{'code': 'TESTCODE'}]
def redeem_once(nickname, code):
    with open(sys.argv[2], 'a') as stream:
        stream.write('attempt\\n')
    time.sleep(0.15)
    return {'success': True}
auto_redeem.redeem_code = redeem_once
assert auto_redeem.process_codes('account-A')
'''
        processes = [subprocess.Popen([sys.executable, '-c', script, str(self.history), str(marker)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for _ in range(2)]
        for process in processes:
            try:
                _, error = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                self.fail('Concurrent redemption process timed out')
            self.assertEqual(process.returncode, 0, error)
        self.assertEqual(marker.read_text().splitlines(), ['attempt'])


if __name__ == '__main__':
    unittest.main()
