"""Exercise the worker processes with stand-in scripts and no Android device."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

# Each file name ends with the case, FAIL, as the cases share the folder.
SCREENSHOTS = """
from pathlib import Path
import os
import subprocess
DATA = PACKAGE = 'dummy'
class EmulatorExited(SystemExit): pass
FAIL = os.environ['FAIL']
crashed, polls, detached, exited, rebooted, installed = (
    Path(f'{name}-{FAIL}') for name in
    ('crashed', 'polls', 'detached', 'exited', 'rebooted', 'installed'))
def mine():
    return crashed.exists() and crashed.read_text() == os.environ['ANDROID_SERIAL']
def adb(command, *args, **kwargs):
    if command == 'devices':
        if mine():
            # After a crash adb lists the emulator, offline, for a while.
            if not polls.exists():
                polls.touch()
                return f'List of devices attached\\n{crashed.read_text()}\\toffline\\n'.encode()
            detached.touch()
        return b'List of devices attached\\n'
    if command == 'install':
        installed.open('a').write(os.environ['ANDROID_SERIAL'] + '\\n')
    if command == 'logcat':
        return b'the log'
def shell(cmd): return '33'
def device(isolated, tmp):
    assert isolated and Path(tmp).is_dir()
    if mine():
        assert detached.exists()
    # 'crash-boot' crashes under a test, then as it boots again.
    if not rebooted.exists() and (
            FAIL == 'boot' and os.environ['ANDROID_SERIAL'] == 'emulator-5576'
            or FAIL == 'crash-boot' and mine()):
        crashed.write_text(os.environ['ANDROID_SERIAL'])
        rebooted.touch()
        raise EmulatorExited('the emulator exited before completing boot')
    return Emulator()
class Emulator:
    # A crashed emulator's process is still there for a moment after adb lost the device.
    def poll(self):
        return 1 if mine() and exited.exists() else None
    def wait(self, timeout):
        if not mine():
            raise subprocess.TimeoutExpired('emulator', timeout)
        exited.touch()
        return 1
def finish_setup(): pass
def restore_profile(backup): pass
def stop_device(emulator): pass
"""
SCRIPT = """
from pathlib import Path
import os, sys
RUNS = ('one', 'two')
if __name__ == '__main__':
    name, fail = ' '.join([Path(__file__).name, *sys.argv[1:]]), os.environ['FAIL']
    Path(f'ran-{fail}').open('a').write(
        f"{name},{os.environ['ANDROID_SERIAL']},{os.environ['DEVTOOLS_PORT']}\\n")
    crashed = Path(f'crashed-{fail}')
    if fail.startswith('crash') and name == 'traffic_test.py --run one' and not crashed.exists():
        crashed.write_text(os.environ['ANDROID_SERIAL'])
        sys.exit(1)
    sys.exit(int(fail == name))
"""
JOBS = ['other_test.py', 'traffic_test.py --run one', 'traffic_test.py --run two']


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
            (tools / 'screenshots.py').write_text(SCREENSHOTS)
            for script in ('traffic_test.py', 'other_test.py'):
                (tools / script).write_text(SCRIPT)
            for fail in ('', *JOBS, 'crash', 'boot', 'crash-boot'):
                with self.subTest(fail=fail):
                    result = subprocess.run([sys.executable, 'tennessine.py', 'test', '--parallel', 'dummy.apk'],
                                            cwd=root, env={**os.environ, 'HOME': tmp, 'FAIL': fail},
                                            text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, int(fail in JOBS), result.stderr)
                    ran = [line.split(',') for line in (root / f'ran-{fail}').read_text().splitlines()]
                    # Every job once, and the crashed one again, on the same emulator.
                    crashed = JOBS[1:2] if fail.startswith('crash') else []
                    self.assertEqual(sorted(name for name, *_ in ran), sorted(JOBS + crashed))
                    for _, serial, port in ran:
                        self.assertEqual(int(port), int(serial.removeprefix('emulator-')) + 4000)
                    # Each emulator has the APK, a crashed one once more.
                    installed = (root / f'installed-{fail}').read_text().split()
                    self.assertEqual(len(set(installed)) + len(crashed), len(installed))
                    # The device's log of the job that failed, and of no other.
                    logs = root / 'work/test-failures'
                    self.assertEqual([path.name for path in logs.glob('*')],
                                     [f'{fail.replace(" ", "-")}.logcat'] if fail in JOBS else [])
                    shutil.rmtree(logs, ignore_errors=True)
