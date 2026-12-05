#!/usr/bin/env python3
"""End-to-end test of setup (src/chrome/browser/setup), on the emulator or a
rooted device, with the browser installed there. Each part starts from a fresh
profile, and finishes setup in one of its three ways.

  Paranoid mode, on a profile that let third-party cookies through: startup
  opens setup over the first tab; the button finishes it with Shut in and every
  privacy and hardening opt-in on (memory tagging excepted: the emulator has no
  MTE), a restart doesn't open it again, and a link from another app opens in
  incognito.
  Use defaults, on a profile with every hardening opt-in on: finishes it with
  Direct and every hardening opt-in off, and a link from another app opens in
  a regular tab.
  A profile that never finished setup, with browser traffic set before (Through
  my server, as an earlier build saved it): setup opens with that preset
  chosen; Keep these choices and finish, on its Browser traffic page, waits
  for the server to answer Test, then finishes it with the preset kept.

traffic_test.py checks what the browser downloads before and after, and
hardening_test.py what the hardening opt-ins do. The test
saves the profile first and puts it back at the end.

Usage: tools/setup_test.py
"""
import http.server
import json
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

from screenshots import ADB, DATA, PACKAGE, UBLOCK, adb, devtools, shell
from xpi_install_test import shows_text, tap_text, wait_for

BACKUP = '/data/local/tmp/setup-test-profile.tar'
LOCAL_STATE = f'{DATA}/app_chrome/Local State'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
SHARED_PREFS = f'{DATA}/shared_prefs/{PACKAGE}_preferences.xml'
WELCOME = 'Choose what the browser does by itself'
ROWS = ('certificates', 'drm', 'extensions', 'content_blocker')
HARDENING_PREFS = ('site_isolation', 'partitioning', 'attack_surface', 'https')
# The server's port on the device, which adb reverse takes to the host.
SERVER_PORT = 8126
# Through my server, as Settings saves it (traffic_test.py's THROUGH_SERVER),
# before setup existed.
THROUGH_SERVER = {'browser_traffic': {
    'server': f'http://localhost:{SERVER_PORT}',
    **{row: {'download': 0, 'route': 1} for row in ('certificates', 'extensions', 'content_blocker')},
}}


def read_json(path):
    text = shell(f"cat '{path}' 2>/dev/null || true")
    return json.loads(text) if text.strip() else {}


def traffic():
    return read_json(LOCAL_STATE).get('browser_traffic', {})


def saved(check, what):
    """Waits until the browser saved what CHECK looks for: it writes its files
    up to 10 s later."""
    try:
        return bool(wait_for(check, 30, what))
    except AssertionError:
        return False


def fresh(local_state=None, preferences=None):
    """A fresh profile, with LOCAL_STATE and PREFERENCES written before its first start."""
    shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
    files = {LOCAL_STATE: local_state, PREFERENCES: preferences}
    if local_state or preferences:
        uid = shell(f'stat -c %u {DATA}').strip()
        shell(f'mkdir -p -m 771 {DATA}/app_chrome/Default')
        with tempfile.TemporaryDirectory() as tmp:
            for device_path, content in files.items():
                if content:
                    path = Path(tmp, 'file.json')
                    path.write_text(json.dumps(content))
                    adb('push', str(path), device_path)
                    shell(f"chmod 600 '{device_path}'")
        shell(f'chown -R {uid}:{uid} {DATA}/app_chrome;'
              f' chcon -R "$(stat -c %C {DATA})" {DATA}/app_chrome')
    start()


def start():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')


def opens_setup():
    try:
        return bool(wait_for(lambda: shows_text(WELCOME), 60, 'setup'))
    except AssertionError:
        return False


def link_in_incognito(tag):
    """Opens a link as another app does (adb's shell); whether its page is in
    another browser context than uBlock Origin's background page had before the
    link, the regular profile's: in incognito."""
    def targets():
        session = devtools()
        found = session.call('Target.getTargets')['targetInfos']
        session.close()
        return found

    regular = wait_for(
        lambda: {t['browserContextId'] for t in targets()
                 if t['url'].startswith(f'chrome-extension://{UBLOCK}/')},
        60, "uBlock Origin's background page")
    address = f'example.com/?outside-{tag}'
    shell(f"am start -a android.intent.action.VIEW -d 'http://{address}' -p {PACKAGE}")
    # The browser may upgrade it to https.
    page = wait_for(
        lambda: next((t['browserContextId'] for t in targets()
                      if t['url'] in (f'http://{address}', f'https://{address}')), None),
        60, 'the page')
    return page not in regular


def hardening(on):
    """Whether every hardening opt-in but memory tagging is ON (or off): the Local State
    prefs, and for the JIT one the JavaScript optimizer setting's default, Block."""
    prefs = read_json(LOCAL_STATE).get('hardening', {})
    optimizer = (read_json(PREFERENCES).get('profile', {})
                 .get('default_content_setting_values', {}).get('javascript_optimizer'))
    return (all(prefs.get(pref, False) is on for pref in HARDENING_PREFS)
            and (optimizer == 2) is on)


def memory_tagging():
    return read_json(LOCAL_STATE).get('hardening', {}).get('memory_tagging', False)


def check(failures, what, ok):
    print(f'  {"ok  " if ok else "FAIL"} {what}', flush=True)
    if not ok:
        failures.append(what)


def paranoid(failures):
    print('paranoid mode', flush=True)
    # content_settings::CookieControlsMode::kIncognitoOnly: third-party cookies let through.
    fresh(preferences={'profile': {'cookie_controls_mode': 2}})
    check(failures, 'startup opens setup', opens_setup())
    check(failures, 'not finished yet', not traffic().get('setup_finished'))
    wait_for(lambda: tap_text('Paranoid mode'), 30, 'Paranoid mode')
    check(failures, 'finished, with Shut in', saved(
        lambda: traffic().get('setup_finished')
        and all(traffic().get(row, {}).get('download') == 1 for row in ROWS),
        'Shut in'))

    def privacy():
        prefs = read_json(PREFERENCES)
        return (prefs.get('enable_do_not_track') is True
                and prefs.get('webrtc', {}).get('ip_handling_policy')
                == 'default_public_interface_only'
                # content_settings::CookieControlsMode::kBlockThirdParty
                and prefs.get('profile', {}).get('cookie_controls_mode') == 1
                and 'name="tennessine.outside_links_in_incognito" value="true"'
                in shell(f"cat '{SHARED_PREFS}'"))
    check(failures, 'every privacy opt-in on', saved(privacy, 'the privacy opt-ins'))
    check(failures, 'every hardening opt-in on',
          saved(lambda: hardening(True), 'the hardening opt-ins'))
    check(failures, 'memory tagging left off, as this device has no MTE', not memory_tagging())
    shell(f'am force-stop {PACKAGE}')
    start()
    time.sleep(15)
    check(failures, 'a restart does not open setup again', not shows_text(WELCOME))
    check(failures, 'a link from another app opens in incognito', link_in_incognito('paranoid'))


def defaults(failures):
    print('use defaults', flush=True)
    fresh(local_state={'hardening': dict.fromkeys(HARDENING_PREFS + ('memory_tagging',), True)},
          preferences={'profile': {'default_content_setting_values': {'javascript_optimizer': 2}}})
    check(failures, 'startup opens setup', opens_setup())
    wait_for(lambda: tap_text('Use defaults'), 30, 'Use defaults')
    check(failures, 'finished, with Direct', saved(
        lambda: traffic().get('setup_finished')
        and not any(traffic().get(row, {}).get('download') for row in ROWS)
        and not any(traffic().get(row, {}).get('route') for row in ROWS),
        'Direct'))
    check(failures, 'every hardening opt-in off, memory tagging too',
          saved(lambda: hardening(False) and not memory_tagging(), 'the hardening opt-ins'))
    check(failures, 'a link from another app opens in a regular tab',
          not link_in_incognito('defaults'))


def serve_connectivity_check():
    """helium-services' connectivity check, which Test asks for, on the host,
    at SERVER_PORT on the device."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    adb('reverse', f'tcp:{SERVER_PORT}', f'tcp:{server.server_address[1]}')
    return server


def kept(failures):
    print('an earlier profile: keep these choices and finish', flush=True)
    fresh(THROUGH_SERVER)
    check(failures, 'startup opens setup', opens_setup())
    wait_for(lambda: tap_text('Next'), 30, 'Next')
    check(failures, 'its preset is chosen',
          saved(lambda: shows_text('Through my server: '), 'Through my server'))
    tap_text('Keep these choices and finish')
    time.sleep(5)
    check(failures, 'it waits for the server to answer Test',
          shows_text('Test the server to continue.') and not traffic().get('setup_finished'))
    server = serve_connectivity_check()
    try:
        wait_for(lambda: tap_text('Test the server'), 30, 'Test the server')
        check(failures, 'the server answers',
              saved(lambda: shows_text('Server answered.'), 'the answer'))
        wait_for(lambda: tap_text('Keep these choices and finish'), 30, 'Keep these choices')
        check(failures, 'finished, with the preset kept', saved(
            lambda: traffic().get('setup_finished')
            and traffic().get('content_blocker', {}).get('route') == 1,
            'Through my server'))
    finally:
        server.shutdown()
        subprocess.run([ADB, 'reverse', '--remove', f'tcp:{SERVER_PORT}'], capture_output=True)


def main():
    adb('root')
    wait_for(lambda: b'\tdevice' in adb('devices'), 30, 'adb as root')
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back; see'
                 ' traffic_test.py for how to restore it.')
    shell(f'am force-stop {PACKAGE}')
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    failures = []
    try:
        paranoid(failures)
        defaults(failures)
        kept(failures)
    finally:
        shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
        shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
