import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

try:
    import portable_runtime
except ImportError:
    portable_runtime = None


class PortableRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(portable_runtime, '需要跨平台运行模块')

    def test_lock_serializes_processes_and_releases_after_exception(self):
        with tempfile.TemporaryDirectory(prefix='bd2 space ') as directory:
            lock = Path(directory) / '锁.lock'
            with self.assertRaisesRegex(ValueError, 'expected'):
                with portable_runtime.file_lock(lock):
                    script = ('from portable_runtime import file_lock\n'
                              'from pathlib import Path\nimport sys\n'
                              'Path(sys.argv[2] + ".ready").write_text("ready")\n'
                              'with file_lock(sys.argv[1]):\n'
                              ' Path(sys.argv[2]).write_text("acquired")\n')
                    marker = Path(directory) / 'result'
                    process = subprocess.Popen([sys.executable, '-c', script, str(lock), str(marker)])
                    try:
                        deadline = time.monotonic() + 10
                        while not Path(str(marker) + '.ready').exists():
                            self.assertIsNone(process.poll())
                            self.assertLess(time.monotonic(), deadline)
                            time.sleep(0.02)
                        with self.assertRaises(subprocess.TimeoutExpired):
                            process.wait(timeout=0.4)
                        self.assertFalse(marker.exists())
                        raise ValueError('expected')
                    finally:
                        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertEqual(marker.read_text(), 'acquired')

    def test_console_handles_chinese_and_emoji_in_redirected_output(self):
        env = dict(os.environ, PYTHONIOENCODING='ascii')
        result = subprocess.run([sys.executable, '-c',
            'from portable_runtime import configure_console; configure_console(); print("签到 ✅")'],
            env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode('utf-8').strip(), '签到 ✅')


if __name__ == '__main__':
    unittest.main()
