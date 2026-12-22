"""Exercise both worker processes with stand-in scripts and no Android device."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class StopDeviceTest(unittest.TestCase):
    def test_emulator_crashes_while_stopping(self):
        # adb fails, as it does with no emulator left, and the emulator ends by itself.
        code = """
import subprocess, screenshots
screenshots.ADB = 'false'
emulator = subprocess.Popen(['sleep', '0.5'])
screenshots.stop_device(emulator)
assert emulator.returncode == 0
"""
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).parent,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


class ParallelTest(unittest.TestCase):
    def test_isolation_failure_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / 'tools'
            tools.mkdir()
            shutil.copy(Path(__file__).resolve().parents[1] / 'tennessine.py', root)
            (root / 'dummy.apk').touch()
            (tools / 'screenshots.py').write_text("""
from pathlib import Path
import os
import subprocess
DATA = PACKAGE = 'dummy'
class EmulatorExited(SystemExit): pass
FAIL = os.environ['FAIL']
crashed, polls, detached, rebooted = (
    Path(f'{name}-{FAIL}') for name in ('crashed', 'polls', 'detached', 'rebooted'))
def adb(command, *args, **kwargs):
    if command == 'devices' and crashed.exists():
        # After a crash adb lists the emulator, offline, for a while.
        polls.write_text(polls.read_text() + '.' if polls.exists() else '.')
        if polls.read_text() == '.':
            return b'List of devices attached\\nemulator-5576\\toffline\\n'
        detached.touch()
        return b'List of devices attached\\n'
    if command == 'install':
        Path(os.environ['ANDROID_SERIAL']).open('a').write('installed\\n')
def shell(cmd): return '33'
def device(isolated, tmp):
    assert isolated and Path(tmp).is_dir()
    if os.environ['ANDROID_SERIAL'] == 'emulator-5576':
        if crashed.exists():
            assert detached.exists()
        # 'crash-boot' crashes under a test, then as it boots again.
        if not rebooted.exists() and (FAIL == 'boot' or FAIL == 'crash-boot' and crashed.exists()):
            crashed.touch()
            rebooted.touch()
            raise EmulatorExited('emulator-5576 exited before completing boot')
    return Emulator()
class Emulator:
    # A crashed emulator's process is still there for a moment after adb lost the device.
    def poll(self):
        return 1 if Path('exited').exists() else None
    def wait(self, timeout):
        if os.environ['ANDROID_SERIAL'] != 'emulator-5576' or not crashed.exists():
            raise subprocess.TimeoutExpired('emulator', timeout)
        Path('exited').touch()
        return 1
def finish_setup(): pass
def stop_device(emulator): pass
""")
            for script in ('traffic_test.py', 'other_test.py'):
                (tools / script).write_text("""
from pathlib import Path
import os, sys
name = Path(__file__).name
Path(name).write_text(os.environ['ANDROID_SERIAL'] + ' ' + os.environ['DEVTOOLS_PORT'])
crashed = Path('crashed-' + os.environ['FAIL'])
if os.environ['FAIL'].startswith('crash') and name == 'traffic_test.py' and not crashed.exists():
    crashed.touch()
    sys.exit(1)
sys.exit(int(os.environ['FAIL'] == name))
""")
            for fail in ('', 'traffic_test.py', 'other_test.py', 'crash', 'boot', 'crash-boot'):
                with self.subTest(fail=fail):
                    result = subprocess.run([sys.executable, 'tennessine.py', 'test', '--parallel', 'dummy.apk'],
                                            cwd=root, env={**os.environ, 'HOME': tmp, 'FAIL': fail},
                                            text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, int(fail.endswith('.py')), result.stderr)
                    self.assertEqual((root / 'traffic_test.py').read_text(), 'emulator-5576 9576')
                    self.assertEqual((root / 'other_test.py').read_text(), 'emulator-5578 9578')
            self.assertEqual((root / 'emulator-5576').read_text().count('installed'), 8)
            self.assertEqual((root / 'emulator-5578').read_text().count('installed'), 6)
