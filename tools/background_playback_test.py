#!/usr/bin/env python3
"""End-to-end test of background playback (patches/tennessine/
background-playback.patch), on the emulator or a device, with the browser
installed there. A local page, reached through `adb reverse`, plays a video
with sound after a tap; the video keeps playing:

  Home: with the browser in the background.
  Screen off: with the screen off.

ffmpeg makes the video.

Usage: tools/background_playback_test.py [APK]
"""
import argparse
import re
import sys
import tempfile
import time

from autoplay_test import evaluate, open_page, write_pages
from screenshots import PACKAGE, adb, shell
from xpi_install_test import serve, wait_for

PLAYED = 'document.querySelector("video").currentTime'


def keeps_playing(session):
    """Whether the video plays on for five seconds."""
    time.sleep(2)  # Android's pause, had it come
    start = evaluate(session, PLAYED)
    time.sleep(5)
    return evaluate(session, PLAYED) - start > 4


def check(name, ok, failures):
    print(f'{name} {"pass" if ok else "FAIL"}')
    if not ok:
        failures.append(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        write_pages(tmp)
        server = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        session = open_page(f'http://127.0.0.1:{port}/tap.html')
        try:
            time.sleep(1)  # the page's first paint
            width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
            shell(f'input tap {width // 2} {height // 2}')
            wait_for(lambda: evaluate(session, PLAYED) > 0, 10, 'the video to play')
            shell('input keyevent KEYCODE_HOME')
            check('Home', keeps_playing(session), failures)
            shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
            time.sleep(2)
            shell('input keyevent KEYCODE_SLEEP')
            check('screen off', keeps_playing(session), failures)
        finally:
            shell('input keyevent KEYCODE_WAKEUP')
            shell('wm dismiss-keyguard')
            evaluate(session, 'document.querySelector("video").pause()')
            session.close()
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print('failed: ' + ', '.join(failures) if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
