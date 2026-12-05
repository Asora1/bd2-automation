import contextlib
import io
import unittest
from unittest.mock import patch

import auto_redeem


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(auto_redeem, 'process_cycle'), '需要将签到接入每轮任务')
        config = patch('auto_redeem.signin.webshop_auth.is_configured', return_value=False)
        config.start()
        self.addCleanup(config.stop)
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def test_signin_failure_still_processes_codes(self):
        with patch('auto_redeem.signin.load_token', return_value='secret'), \
             patch('auto_redeem.signin.run_all', side_effect=RuntimeError('secret')), \
             patch('auto_redeem.process_codes') as redeem:
            self.assertFalse(auto_redeem.process_cycle('nickname'))
            redeem.assert_called_once_with('nickname')
        self.assertNotIn('secret', self.output.getvalue())

    def test_missing_token_keeps_existing_redemption(self):
        with patch('auto_redeem.signin.load_token', return_value=None), \
             patch('auto_redeem.process_codes') as redeem:
            self.assertTrue(auto_redeem.process_cycle('nickname'))
            redeem.assert_called_once_with('nickname')
        self.assertIn('Token', self.output.getvalue())

    def test_signin_only_works_without_nickname(self):
        with patch('auto_redeem.signin.load_token', return_value='secret'), \
             patch('auto_redeem.signin.run_all', return_value={'success': True, 'results': []}), \
             patch('auto_redeem.process_codes') as redeem:
            self.assertTrue(auto_redeem.process_cycle(None, signin_only=True))
            redeem.assert_not_called()

    def test_signin_only_fails_without_token(self):
        with patch('auto_redeem.signin.load_token', return_value=None):
            self.assertFalse(auto_redeem.process_cycle(None, signin_only=True))

    def test_skip_signin_does_not_read_credentials(self):
        with patch('auto_redeem.signin.load_token', side_effect=AssertionError('must not read')), \
             patch('auto_redeem.process_codes') as redeem:
            self.assertTrue(auto_redeem.process_cycle('nickname', skip_signin=True))
            redeem.assert_called_once_with('nickname')


if __name__ == '__main__':
    unittest.main()
