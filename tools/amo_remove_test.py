#!/usr/bin/env python3
"""End-to-end test of navigator.mozAddonManager on addons.mozilla.org (AMO) on Android
(zakius/dubna#541), on the emulator or a rooted device, with the browser installed there.

A local HTTPS server, which --host-resolver-rules maps addons.mozilla.org and example.com to,
stands in for both. AMO's page finds an installed add-on by its Gecko ID and asks for its removal:
without a tap nothing opens, and after one the browser asks in its own dialog, where the test
cancels, then removes the add-on. example.com and a frame of AMO's own page have no
navigator.mozAddonManager. With APK, it first installs that build over the installed one (an
x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/amo_remove_test.py [APK]
"""
import argparse
import http.server
import json
import sys
import tempfile
import time
from pathlib import Path

from amo_user_agent_test import AMO, COMMAND_LINE, OTHER, certificate, page, serve
from extensions_test import EXTENSIONS, backgrounds, developer_mode, restart, write_extension
from screenshots import PACKAGE, Devtools, adb, shell
from xpi_install_test import extension_id, open_tab, shows_text, tap_text, wait_for, wait_loaded

GECKO_ID = 'amo-remove@tennessine.test'
NAME = 'AMO remove test'
HAS_MANAGER = "'mozAddonManager' in navigator"


class Handler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        self.request.do_handshake()  # in this connection's own thread
        super().setup()

    def do_GET(self):
        body = '<!doctype html><meta name="viewport" content="width=device-width"><p>page'
        if self.path.startswith('/framed'):
            body += f'<iframe src="https://{AMO}/page"></iframe>'
        data = body.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def open_page(url):
    url += f'?{time.time()}'  # not a tab that an earlier run left
    open_tab(url)
    target = wait_for(lambda: page(url), 30, url)
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_loaded(session, url)
    return session


def evaluate(session, expression, tapped=False):
    result = session.call('Runtime.evaluate', expression=expression, awaitPromise=True,
                          returnByValue=True, userGesture=tapped)
    assert 'exceptionDetails' not in result, result['exceptionDetails']
    return result['result'].get('value')


def ask_removal(session, tapped):
    evaluate(session, f'''window.answer = undefined;
        void navigator.mozAddonManager.getAddonByID({json.dumps(GECKO_ID)})
            .then(addOn => addOn.uninstall()).then(answer => {{ window.answer = answer; }})''', tapped)


def answer_dialog(session, button, answer):
    wait_for(lambda: shows_text(f'Remove "{NAME}"?'), 30, 'the dialog')
    time.sleep(1)  # the dialog ignores taps for a moment after it opens
    wait_for(lambda: tap_text(button), 30, button)
    wait_for(lambda: evaluate(session, 'window.answer') is answer, 30, f'the answer {answer}')
    wait_for(lambda: not shows_text(f'Remove "{NAME}"?'), 30, 'the dialog to close')


def run():
    addon_id = extension_id(GECKO_ID)
    wait_for(lambda: backgrounds(addon_id), 30, 'the add-on to start')
    for url, expected in ((f'https://{OTHER}/page', [False]), (f'https://{AMO}/framed', [True, False])):
        session = open_page(url)
        found = evaluate(session, f'''[{HAS_MANAGER}, ...Array.from(
            frames, frame => 'mozAddonManager' in frame.navigator)]''')
        session.close()
        assert found == expected, f'{url}: {found}'
    session = open_page(f'https://{AMO}/page')
    found = evaluate(session, '''Promise.all(["%s", "none@tennessine.test"].map(
        id => navigator.mozAddonManager.getAddonByID(id).then(addOn => addOn && addOn.id)))''' % GECKO_ID)
    assert found == [GECKO_ID, None], found
    ask_removal(session, tapped=False)
    wait_for(lambda: evaluate(session, 'window.answer') is False, 30, 'the refusal without a tap')
    assert not shows_text(f'Remove "{NAME}"?'), 'a dialog without a tap'
    ask_removal(session, tapped=True)
    answer_dialog(session, 'Cancel', False)
    assert backgrounds(addon_id), 'the add-on went after Cancel'
    ask_removal(session, tapped=True)
    answer_dialog(session, 'Remove', True)
    wait_for(lambda: not backgrounds(addon_id), 30, 'the add-on to go')
    session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        write_extension(tmp / 'add-on', {
            'manifest.json': json.dumps({
                'manifest_version': 2, 'name': NAME, 'version': '1.0',
                'browser_specific_settings': {'gecko': {'id': GECKO_ID}},
                'background': {'scripts': ['background.js']}}),
            'background.js': 'window.started = true;'})
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        adb('push', str(tmp / 'add-on'), f'{EXTENSIONS}/add-on')
        spki = certificate(tmp)
        server = serve(tmp, Handler)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        rules = f'MAP {AMO} 127.0.0.1:{port},MAP {OTHER} 127.0.0.1:{port}'
        (tmp / 'command-line').write_text(f'_ --host-resolver-rules="{rules}"'
                                          f' --ignore-certificate-errors-spki-list={spki}'
                                          f' --load-extension={EXTENSIONS}/add-on\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            # Unpacked extensions run in developer mode only.
            restart()
            run()
        finally:
            developer_mode(was_developer_mode)
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'am force-stop {PACKAGE}')
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print('all passed')


if __name__ == '__main__':
    main()
