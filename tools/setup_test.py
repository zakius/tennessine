#!/usr/bin/env python3
"""End-to-end test of setup (src/chrome/browser/setup), on the emulator or a
rooted device, with the browser installed there. Each part starts from a fresh
profile, and finishes setup in one of its three ways.

  Paranoid mode: startup opens setup over the first tab; the button finishes
  it with Shut in and every privacy opt-in on, and a restart doesn't open it
  again.
  Use defaults: finishes it with Direct.
  A profile that never finished setup, with browser traffic set before (Through
  my server, as an earlier build saved it): setup opens with that preset
  chosen, and Keep these choices and finish, on its Browser traffic page,
  finishes it with the preset kept.

traffic_test.py checks what the browser downloads before and after. The test
saves the profile first and puts it back at the end.

Usage: tools/setup_test.py
"""
import json
import sys
import tempfile
import time
from pathlib import Path

from screenshots import DATA, PACKAGE, adb, shell
from xpi_install_test import shows_text, tap_text, wait_for

BACKUP = '/data/local/tmp/setup-test-profile.tar'
LOCAL_STATE = f'{DATA}/app_chrome/Local State'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
SHARED_PREFS = f'{DATA}/shared_prefs/{PACKAGE}_preferences.xml'
WELCOME = 'Choose what the browser does by itself'
ROWS = ('certificates', 'drm', 'extensions', 'content_blocker')
# Through my server, as Settings saves it (traffic_test.py's THROUGH_SERVER),
# before setup existed.
THROUGH_SERVER = {'browser_traffic': {
    'server': 'http://localhost:8125',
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


def fresh(local_state=None):
    """A fresh profile, with LOCAL_STATE written before its first start."""
    shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
    if local_state:
        uid = shell(f'stat -c %u {DATA}').strip()
        shell(f'mkdir -p -m 771 {DATA}/app_chrome')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'Local State')
            path.write_text(json.dumps(local_state))
            adb('push', str(path), LOCAL_STATE)
        shell(f"chmod 600 '{LOCAL_STATE}'; chown -R {uid}:{uid} {DATA}/app_chrome;"
              f' chcon -R "$(stat -c %C {DATA})" {DATA}/app_chrome')
    start()


def start():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')


def opens_setup():
    try:
        return bool(wait_for(lambda: shows_text(WELCOME), 60, 'setup'))
    except AssertionError:
        return False


def check(failures, what, ok):
    print(f'  {"ok  " if ok else "FAIL"} {what}', flush=True)
    if not ok:
        failures.append(what)


def paranoid(failures):
    print('paranoid mode', flush=True)
    fresh()
    check(failures, 'startup opens setup', opens_setup())
    check(failures, 'not finished yet', not traffic().get('setup_finished'))
    wait_for(lambda: tap_text('Paranoid mode'), 30, 'Paranoid mode')
    check(failures, 'finished, with Shut in', saved(
        lambda: traffic().get('setup_finished')
        and all(traffic().get(row, {}).get('download') == 1 for row in ROWS),
        'Shut in'))

    def privacy():
        # Missing is the default: Helium's, for cookies, is on.
        prefs = read_json(PREFERENCES)
        return (prefs.get('enable_do_not_track') is True
                and prefs.get('webrtc', {}).get('ip_handling_policy')
                == 'default_public_interface_only'
                # content_settings::CookieControlsMode::kBlockThirdParty
                and prefs.get('profile', {}).get('cookie_controls_mode', 1) == 1
                and 'name="tennessine.outside_links_in_incognito" value="true"'
                in shell(f"cat '{SHARED_PREFS}'"))
    check(failures, 'every privacy opt-in on', saved(privacy, 'the privacy opt-ins'))
    shell(f'am force-stop {PACKAGE}')
    start()
    time.sleep(15)
    check(failures, 'a restart does not open setup again', not shows_text(WELCOME))


def defaults(failures):
    print('use defaults', flush=True)
    fresh()
    check(failures, 'startup opens setup', opens_setup())
    wait_for(lambda: tap_text('Use defaults'), 30, 'Use defaults')
    check(failures, 'finished, with Direct', saved(
        lambda: traffic().get('setup_finished')
        and not any(traffic().get(row, {}).get('download') for row in ROWS)
        and not any(traffic().get(row, {}).get('route') for row in ROWS),
        'Direct'))


def kept(failures):
    print('an earlier profile: keep these choices and finish', flush=True)
    fresh(THROUGH_SERVER)
    check(failures, 'startup opens setup', opens_setup())
    wait_for(lambda: tap_text('Next'), 30, 'Next')
    check(failures, 'its preset is chosen',
          saved(lambda: shows_text('Through my server: '), 'Through my server'))
    wait_for(lambda: tap_text('Keep these choices and finish'), 30, 'Keep these choices')
    check(failures, 'finished, with the preset kept', saved(
        lambda: traffic().get('setup_finished')
        and traffic().get('content_blocker', {}).get('route') == 1,
        'Through my server'))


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
