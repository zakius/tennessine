#!/usr/bin/env python3
"""The WebExtensions climb's test score on Android (dubna's
webextensions/README.md, "Test score"): Firefox for Android's own WebExtensions
tests, ported to the emulator.

It runs the port (`port` in dubna's webextensions/firefox-android-tests.json, a
file in firefox/ made with extension_test_utils.py) of each test file whose
state is `ported`, one after another, each with a browser start of its own. A
port passes when all its tests pass.

A full run writes <dubna>/webextensions/score/tennessine-firefox-tests.json, as
oganesson's tools/e2e/firefox_tests.py writes the desktop score. --only runs
some ports and writes nothing. Either way it prints each port's result next to
the committed score's (HEAD of the --dubna tree), then each of its tests. It
exits 3 when a test that passed then and still exists doesn't pass now (DOWN);
any other exit status but 0 means the run itself failed.

It is not one of ./tennessine.py test's tests: ports of what the browser lacks
fail until it has it. It starts the emulator when no device is attached and
stops it again, and takes the lock that ./tennessine.py test takes. With APK, it
first installs that build over the installed one (an x86_64 build for the
emulator: ./tennessine.py build x64).

Usage: tools/firefox_tests.py [--only PORT[,PORT...]] [--dubna DIR] [APK]
  PORT: a port's file name, such as firefox/test_ext_tabs_get.py
  DIR: the dubna checkout with the list, which gets the score; by default the
    submodule
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from extension_test_utils import DEVICE_FOLDER
from extensions_test import COMMAND_LINE, developer_mode, restart
from screenshots import PACKAGE, adb, device, finish_setup, shell, stop_device

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = Path.home() / '.cache'
SCORE = 'webextensions/score/tennessine-firefox-tests.json'
# A port's longest run: its start of the browser, and tests that time out.
TIMEOUT = 900
# The longest failure a score keeps.
ERROR_LENGTH = 300
# The exit status for a drop; 1 is any other failure of the run.
DOWN = 3


def module_of(port):
    return port.removesuffix('.py').replace('/', '.')


def test_names(port):
    """The names of the port's tests, without running them."""
    suite = unittest.defaultTestLoader.loadTestsFromName(module_of(port))
    return [test.id().rsplit('.', 1)[-1] for tests in suite for test in tests]


def first_failure(output):
    """The first failure's message in unittest's output: the line after the
    traceback of the first FAIL or ERROR block."""
    for block in re.split(r'^={70}$', output, flags=re.M)[1:]:
        lines = [line for line in block.splitlines() if line.strip()]
        trace = next((i for i, line in enumerate(lines) if line.startswith('Traceback')), None)
        if trace is not None:
            message = next((line for line in lines[trace + 1:] if not line.startswith(' ')), '')
            return f'{lines[0]}: {message}'[:ERROR_LENGTH]
    return (output.strip().splitlines() or ['no output'])[-1][:ERROR_LENGTH]


def run_port(port, names):
    """Whether the port passes, its first failure, and its tests that pass."""
    try:
        done = subprocess.run([sys.executable, '-m', 'unittest', '-v', module_of(port)], cwd=HERE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              errors='replace', timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        # Killed, so its own cleanup didn't run.
        shell(f'am force-stop {PACKAGE}; rm -rf {COMMAND_LINE} {DEVICE_FOLDER}')
        return False, f'timed out after {TIMEOUT}s', []
    if not done.returncode:
        return True, None, names
    failed = re.findall(r'^(?:FAIL|ERROR): (\w+) \(', done.stdout, re.M)
    # A failure outside the tests (setUpClass) fails them all.
    passing = [name for name in names if name not in failed] if set(failed) <= set(names) else []
    return False, first_failure(done.stdout), passing if failed else []


def committed_score(dubna):
    """The score committed in the dubna tree, which no run overwrites."""
    if subprocess.run(['git', '-C', str(dubna), 'ls-tree', '--name-only', 'HEAD', SCORE], check=True,
                      capture_output=True, text=True).stdout:
        return json.loads(subprocess.run(['git', '-C', str(dubna), 'show', f'HEAD:{SCORE}'],
                                         check=True, capture_output=True).stdout)
    return {}


def prepare(apk):
    """The browser, ready to start without its setup or Android's prompts."""
    adb('root')
    adb('wait-for-device', timeout=60)
    if apk:
        adb('install', '-r', apk)
        # Android has the permission from 13 (API 33) on.
        if int(shell('getprop ro.build.version.sdk')) >= 33:
            shell(f'pm grant {PACKAGE} android.permission.POST_NOTIFICATIONS')
    shell(f'am force-stop {PACKAGE}')
    finish_setup()


def head(tree):
    return subprocess.run(['git', '-C', str(tree), 'rev-parse', 'HEAD'], check=True,
                          capture_output=True, text=True).stdout.strip()


def run(ported, old):
    """Runs the ports and prints their results; returns these, and whether a
    test dropped."""
    results, down = {}, False
    for number, test in enumerate(ported, 1):
        names = test_names(test['port'])
        passed, error, passing = run_port(test['port'], names)
        results[test['path']] = {'port': test['port'], 'passed': passed, 'error': error,
                                 'passing': passing}
        before = old.get(test['path'], {})
        dropped = sorted((set(before.get('passing', [])) & set(names)) - set(passing))
        down = down or bool(dropped)
        print(f"{number}/{len(ported)} {test['port']}: {before.get('passed', '-')} -> {passed}"
              f"{'  DOWN: ' + ', '.join(dropped) if dropped else ''}{'  ' + error if error else ''}")
        for name in names:
            print('  pass' if name in passing else '  FAIL', name, flush=True)
    return results, down


def run_in_developer_mode(ported, old):
    """run() with developer mode on, which the ports need: here, so that each
    doesn't turn it on and off, and one that gets killed doesn't leave it on."""
    restart()
    was_on = developer_mode(True)
    try:
        return run(ported, old)
    finally:
        if not was_on:
            restart()
            developer_mode(False)
            # The browser saves its preferences as it goes to the background.
            shell('input keyevent KEYCODE_HOME')
            time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('apk', nargs='?')
    parser.add_argument('--only', help='the ports to run, comma-separated')
    parser.add_argument('--dubna', type=Path, default=ROOT / 'dubna',
                        help='the dubna checkout with the list, which gets the score')
    args = parser.parse_args()
    tests = json.loads((args.dubna / 'webextensions/firefox-android-tests.json').read_text())['tests']
    ported = [test for test in tests if test['state'] == 'ported']
    if args.only:
        only = set(args.only.split(','))
        ported = [test for test in ported if test['port'] in only]
        if unknown := only - {test['port'] for test in ported}:
            sys.exit(f'not ported: {unknown}')
    old = committed_score(args.dubna).get('tests', {})

    with (CACHE / 'tennessine-tests.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('another test session holds the tennessine AVD')
        # Short, disk-backed paths for the emulator's sockets and overlays.
        with tempfile.TemporaryDirectory(prefix='tn-', dir=CACHE) as tmp:
            os.environ['TMPDIR'] = tmp
            emulator = device(tmp=tmp)
            try:
                prepare(args.apk)
                version = re.search(r'versionName=(\S+)', shell(f'dumpsys package {PACKAGE}'))[1]
                results, down = run_in_developer_mode(ported, old)
            finally:
                stop_device(emulator)

    if not args.only:
        score = {
            'date': datetime.date.today().isoformat(),
            'browser': f'tennessine {version}',
            'commits': {'tennessine': head(ROOT), 'dubna': head(ROOT / 'dubna')},
            'passing': sum(result['passed'] for result in results.values()),
            'ported': len(results),
            'total': sum(test['state'] != 'n/a' for test in tests),
            'tests': results,
        }
        path = args.dubna / SCORE
        path.write_text(json.dumps(score, indent=1, ensure_ascii=False) + '\n')
        print(f"{path}: {score['passing']} of {score['ported']} ported files pass, "
              f"of {score['total']}")
    return DOWN if down else 0


if __name__ == '__main__':
    sys.exit(main())
