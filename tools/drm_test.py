#!/usr/bin/env python3
"""End-to-end test of browser traffic's DRM row (docs/patch-decisions.md), on
the emulator or a rooted device, with the browser installed there. A local
page, reached through `adb reverse`, asks for Widevine:

  Automatic: the page gets it, with no prompt.
  On request: Chromium's protected content prompt shows, and the page has no
  answer until the user chooses. Allow gives the page Widevine.

Each case is on a site of its own: Allow stays as the site's setting. The test
puts Local State and the profile's Preferences back at the end.

Usage: tools/drm_test.py [APK]
"""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from screenshots import DATA, PACKAGE, Devtools, adb, finish_setup, shell
from xpi_install_test import serve, shows_text, tap_text, targets, wait_for

FILES = {'local_state': f'{DATA}/app_chrome/Local State',
         'preferences': f'{DATA}/app_chrome/Default/Preferences'}
BACKUP = '/data/local/tmp/drm-test-'
PROMPT = 'wants to play protected content'
AUTOMATIC, ON_REQUEST = 0, 1
ASK = '''navigator.requestMediaKeySystemAccess('com.widevine.alpha', [{
  initDataTypes: ['cenc'],
  videoCapabilities: [{contentType: 'video/mp4; codecs="avc1.42E01E"'}],
}]).then(() => window.drm = 'granted', e => window.drm = e.name);'''


def evaluate(session, expression):
    result = session.call('Runtime.evaluate', expression=expression, returnByValue=True)
    return result['result'].get('value')


def ask(origin, download):
    """Starts the browser with the DRM row at DOWNLOAD, and has a page of ORIGIN
    ask for Widevine; returns a DevTools session with the page."""
    shell(f'am force-stop {PACKAGE}')
    text = shell(f"cat '{FILES['local_state']}' 2>/dev/null || true")
    traffic = json.loads(text).get('browser_traffic', {}) if text.strip() else {}
    traffic['drm'] = {'download': download}
    finish_setup({'browser_traffic': traffic})
    url = f'{origin}/drm.html?{time.monotonic_ns()}'
    shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')
    target = wait_for(lambda: next((t for t in targets()
                                    if t['type'] == 'page' and t['url'] == url), None),
                      30, url)
    session = Devtools(target['webSocketDebuggerUrl'])
    # The target lists the URL while the tab still shows its initial about:blank.
    wait_for(lambda: evaluate(session, 'document.title') == 'drm', 30, f'the page {url}')
    evaluate(session, ASK)
    return session


def answer(session):
    return evaluate(session, 'window.drm')


def check(name, actual, expected, failures):
    print(f'{name} {"pass" if actual == expected else "FAIL"}')
    if actual != expected:
        failures.append(name)


def run(origin, other_origin, failures):
    page = ask(origin, AUTOMATIC)
    check('Automatic: Widevine', wait_for(lambda: answer(page), 30, 'the answer'),
          'granted', failures)
    check('Automatic: no prompt', shows_text(PROMPT), False, failures)
    page.close()

    page = ask(other_origin, ON_REQUEST)
    check('On request: prompt', bool(wait_for(lambda: shows_text(PROMPT), 30, 'the prompt')),
          True, failures)
    check('On request: no answer yet', answer(page), None, failures)
    wait_for(lambda: tap_text('Allow'), 30, 'Allow')
    check('On request: Allow gives Widevine', wait_for(lambda: answer(page), 30, 'the answer'),
          'granted', failures)
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    adb('root')
    wait_for(lambda: b'\tdevice' in adb('devices'), 30, 'adb as root')
    shell(f'am force-stop {PACKAGE}')
    # A browser never started has neither file yet.
    for name, path in FILES.items():
        shell(f"cp '{path}' {BACKUP}{name} || rm -f {BACKUP}{name}")
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'drm.html').write_text('<!doctype html><title>drm</title>'
                                         '<meta name="viewport" content="width=device-width">')
        server = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        try:
            # Two sites through adb reverse, both secure contexts, which EME needs.
            run(f'http://localhost:{port}', f'http://127.0.0.1:{port}', failures)
        except AssertionError as error:
            failures.append(str(error))
            print(f'FAIL: {error}')
        finally:
            shell(f'am force-stop {PACKAGE}')
            uid = shell(f'stat -c %u {DATA}').strip()
            for name, path in FILES.items():
                shell(f"if [ -e {BACKUP}{name} ]; then cp {BACKUP}{name} '{path}';"
                      f" chown {uid}:{uid} '{path}'; restorecon '{path}'; rm {BACKUP}{name};"
                      f" else rm -f '{path}'; fi")
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print('failed: ' + ', '.join(failures) if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
