#!/usr/bin/env python3
"""End-to-end test of setup (src/chrome/browser/setup), on the emulator or a
rooted device, with the browser installed there. Each part starts from a fresh
profile, and finishes setup in one of its three ways.

  Paranoid mode, on a profile that let third-party cookies through: startup
  opens setup over the first tab; the button finishes it with Shut in and every
  privacy and hardening opt-in on (memory tagging excepted: the emulator has no
  MTE), a restart doesn't open it again, and a link from another app opens in
  incognito, where Back goes back to that app.
  Use defaults, on a profile with every hardening opt-in on: finishes it with
  Direct and every hardening opt-in off, and a link from another app opens in
  a regular tab.
  A profile that never finished setup, with browser traffic set before (Through
  my server, as an earlier build saved it): setup opens with that preset
  chosen; Keep these choices and finish, on its Browser traffic page, waits
  for the server to answer Test, and the answer outlives a font size change,
  which recreates the activity; then finishes it with the preset kept.
  Paranoid mode while a policy turns incognito off: a link from another app
  opens in a regular tab, not nowhere, whether the browser runs or the link
  starts it, also with incognito in its own window, as on a large screen; Back
  goes back to that app. So does a link that starts the browser before it has
  cached the policy.
  A search engine, a theme (which recreates the activity) and an address bar
  position chosen on their own settings screens show on setup's page on the
  way back, and Make default makes the browser Android's default browser,
  which the page then says; the default browser is put back after.
  Its Firefox Sync page sets the account server. Restart now on its hardening
  page, after every page before it: setup opens on that page again, not on
  its first.

traffic_test.py checks what the browser downloads before and after, and
hardening_test.py what the hardening opt-ins do. The test
saves the profile first and puts it back at the end. The policy comes from the
command line (--policy), which a userdebug build, as the emulator's, reads.

Usage: tools/setup_test.py
"""
import html
import http.server
import json
import re
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

from hardening_test import INTRO as HARDENING_INTRO
from hardening_test import RESTART, pid, scroll_until
from screenshots import ADB, DATA, PACKAGE, UBLOCK, adb, devtools, shell
from ublock_test import evaluate
from xpi_install_test import shows_text, tap_text, wait_for
from xpi_install_test import targets as listed_targets

BACKUP = '/data/local/tmp/setup-test-profile.tar'
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
LOCAL_STATE = f'{DATA}/app_chrome/Local State'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
SHARED_PREFS = f'{DATA}/shared_prefs/{PACKAGE}_preferences.xml'
WELCOME = 'Welcome to tennessine'
# Each page's lead (Appearance's title: it has none), in order after Welcome.
SYNC_LEAD = 'syncs bookmarks, history, passwords and open tabs with Firefox'
TRAFFIC_LEAD = 'keep itself up to date?'
SEARCH_LEAD = 'Used by the address bar.'
PASSWORDS_LEAD = 'offer to save the passwords you type?'
PRIVACY_LEAD = 'Privacy and security has each of these too.'
DEFAULT_LEAD = 'your default browser?'
BROWSER_ROLE = 'android.app.role.BROWSER'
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
        print('  in front:', shell('dumpsys window | grep mCurrentFocus || true').strip(), flush=True)
        return False


def link_in_incognito(tag, cold=False, uncached=False):
    """Opens a link as another app does (adb's shell), into the running
    browser or, with COLD, one it starts, with UNCACHED without the policies
    it cached for its start (PolicyCache); whether its page is in another browser
    context than the regular profile's: in incognito."""
    def targets():
        try:
            session = devtools()
        except OSError:
            # A browser that is starting has no DevTools socket yet.
            return []
        found = session.call('Target.getTargets')['targetInfos']
        session.close()
        return found

    def regular():
        """The regular profile's browser context: its uBlock Origin background
        page's. uBlock Origin's split incognito mode gives incognito one too."""
        def find():
            listed = {t['id']: t for t in listed_targets()}
            for target in targets():
                page = listed.get(target['targetId'])
                if not page or not target['url'].startswith(f'chrome-extension://{UBLOCK}/'):
                    continue
                try:
                    if evaluate(page, 'chrome.extension.inIncognitoContext') is False:
                        return target['browserContextId']
                except OSError:
                    pass  # closed meanwhile
            return None
        return wait_for(find, 60, "uBlock Origin's background page")

    if cold:
        shell(f'am force-stop {PACKAGE}')
        if uncached:
            shell(f'rm {DATA}/shared_prefs/Components.Policy.xml')
    else:
        regular()
    address = f'example.com/?outside-{tag}'
    shell(f"am start -a android.intent.action.VIEW -d 'http://{address}' -p {PACKAGE}")
    # The browser may upgrade it to https.
    page = wait_for(
        lambda: next((t['browserContextId'] for t in targets()
                      if t['url'] in (f'http://{address}', f'https://{address}')), None),
        60, 'the page')
    return page != regular()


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


def back_goes_to_the_other_app():
    """Back on a link's page, the first of its tab: whether the browser leaves
    the screen, as from a tab another app opened (adb's shell: the home screen
    comes back)."""
    def browser_shown():
        return any(PACKAGE in line for line in shell('dumpsys activity activities').splitlines()
                   if 'ResumedActivity' in line)
    shell('input keyevent KEYCODE_BACK')
    try:
        return bool(wait_for(lambda: not browser_shown(), 15, 'the browser to leave'))
    except AssertionError:
        return False


def link_opens(tag, cold=False, uncached=False):
    """'incognito' or 'regular', where a link from another app opens, or
    'nowhere'."""
    try:
        return 'incognito' if link_in_incognito(tag, cold, uncached) else 'regular'
    except AssertionError:
        return 'nowhere'


def activity_object():
    """The app's object of its activity on top, which a recreated activity
    replaces."""
    top = shell('dumpsys activity top')
    return re.search(rf'ACTIVITY {PACKAGE}/.*\n\s*Local Activity (\w+)', top)[1]


def next_page(lead):
    """Taps Next, and waits for the page whose lead is LEAD."""
    scroll_until(lambda: tap_text('Next'), 'Next')
    wait_for(lambda: shows_text(lead), 30, lead)
    time.sleep(1)  # the page's animation, which a tap would land in


def check(failures, what, ok):
    print(f'  {"ok  " if ok else "FAIL"} {what}', flush=True)
    if not ok:
        failures.append(what)


def without_help_bubbles(flags=''):
    """The browser's next starts show no in-product help, and have FLAGS: on a fresh profile a
    bubble, such as page info's, comes up a moment after a link's page and takes the first Back.
    The flags last until incognito_off() ends."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, 'command-line')
        path.write_text(f'_ --propagate-iph-for-testing {flags}\n')
        adb('push', str(path), COMMAND_LINE)
    shell(f'chmod 644 {COMMAND_LINE}')


def paranoid(failures):
    print('paranoid mode', flush=True)
    without_help_bubbles()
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
                and prefs.get('helium', {}).get('global_privacy_control') is True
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
    check(failures, 'Back goes back to that app', back_goes_to_the_other_app())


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
    next_page(SYNC_LEAD)
    next_page(TRAFFIC_LEAD)
    check(failures, 'its preset is chosen',
          saved(lambda: shows_text('Through my server: '), 'Through my server'))
    tap_text('Keep these choices and finish')
    time.sleep(5)
    check(failures, 'it waits for the server to answer Test',
          shows_text('Test the server to continue') and not traffic().get('setup_finished'))
    server = serve_connectivity_check()
    try:
        wait_for(lambda: tap_text('Test'), 30, 'Test')
        check(failures, 'the server answers',
              saved(lambda: shows_text('Server answered.'), 'the answer'))
        # Settings handles a rotation itself; a font size change recreates it.
        scale = shell('settings get system font_scale').strip()
        activity = activity_object()
        shell(f'settings put system font_scale {1.3 if scale == "1.15" else 1.15}')
        try:
            wait_for(lambda: activity_object() != activity, 30, 'the activity to be recreated')
            check(failures, 'a recreated activity keeps the answer',
                  saved(lambda: shows_text('Server answered.'), 'the answer'))
        finally:
            shell('settings delete system font_scale' if scale == 'null'
                  else f'settings put system font_scale {scale}')
        time.sleep(5)
        wait_for(lambda: tap_text('Keep these choices and finish'), 30, 'Keep these choices')
        check(failures, 'finished, with the preset kept', saved(
            lambda: traffic().get('setup_finished')
            and traffic().get('content_blocker', {}).get('route') == 1,
            'Through my server'))
    finally:
        server.shutdown()
        subprocess.run([ADB, 'reverse', '--remove', f'tcp:{SERVER_PORT}'], capture_output=True)


def incognito_off(failures, window=False):
    """With WINDOW, incognito opens in a window of its own, as on a large
    screen."""
    print('paranoid mode while a policy turns incognito off'
          + (', incognito in its own window' if window else ''), flush=True)
    # IncognitoModeAvailability 1: incognito is unavailable. In single quotes, the browser's
    # reading of the file keeps the JSON's double ones.
    flags = """--policy='{"IncognitoModeAvailability":1}'"""
    flags += ' --open-incognito-as-window' if window else ''
    without_help_bubbles(flags)
    try:
        fresh()
        check(failures, 'startup opens setup', opens_setup())
        wait_for(lambda: tap_text('Paranoid mode'), 30, 'Paranoid mode')
        check(failures, 'the outside links opt-in on', saved(
            lambda: 'name="tennessine.outside_links_in_incognito" value="true"'
            in shell(f"cat '{SHARED_PREFS}'"), 'the opt-in'))
        tag = 'incognito-off-window' if window else 'incognito-off'
        where = link_opens(tag)
        check(failures, f'a link from another app opens in a regular tab ({where})',
              where == 'regular')
        check(failures, 'Back goes back to that app', back_goes_to_the_other_app())
        where = link_opens(f'{tag}-cold', cold=True)
        check(failures, f'so does one that starts the browser ({where})', where == 'regular')
        check(failures, 'Back goes back to that app', back_goes_to_the_other_app())
        where = link_opens(f'{tag}-uncached', cold=True, uncached=True)
        check(failures, f'and one that starts it with no policy cached ({where})',
              where == 'regular')
    finally:
        shell(f'rm -f {COMMAND_LINE}')


def restart_resumes(failures):
    print('restart now during setup', flush=True)
    fresh()
    check(failures, 'startup opens setup', opens_setup())
    next_page(SYNC_LEAD)
    wait_for(lambda: tap_text("Use Mozilla.*servers"), 30, "Use Mozilla's servers")
    check(failures, 'the Firefox Sync page sets the account server', saved(
        lambda: shows_text('https://accounts.firefox.com'), "Mozilla's account server"))
    for lead in (TRAFFIC_LEAD, SEARCH_LEAD, 'Appearance', PASSWORDS_LEAD, PRIVACY_LEAD,
                 HARDENING_INTRO):
        next_page(lead)
    scroll_until(lambda: tap_text('Isolate every site'), 'Isolate every site')
    old = pid()
    scroll_until(lambda: tap_text(RESTART), RESTART)
    wait_for(lambda: pid() and pid() != old, 60, 'the browser to restart')
    check(failures, 'setup opens on its hardening page again', saved(
        lambda: shows_text(HARDENING_INTRO), 'the hardening page'))
    check(failures, 'not on its first', not shows_text(WELCOME))


def nodes():
    """The views on screen, as (text, bounds), in the dump's order. Settings'
    main page stays behind setup, and comes first: setup's views are the last
    ones with their text."""
    shell('uiautomator dump /sdcard/ui.xml')
    found = []
    for node in re.findall(r'<node [^>]*>', shell('cat /sdcard/ui.xml')):
        text = re.search(r' text="([^"]*)"', node)
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
        if text and bounds:
            found.append((html.unescape(text[1]), tuple(map(int, bounds.groups()))))
    return found


def tap_last(text):
    """Taps the last view whose text is TEXT; False if none shows it."""
    matches = [bounds for found, bounds in nodes() if found == text]
    if not matches:
        return False
    x1, y1, x2, y2 = matches[-1]
    shell(f'input tap {(x1 + x2) // 2} {(y1 + y2) // 2}')
    return True


def row_shows(row, text):
    """Whether setup's ROW (its last view titled ROW) has TEXT after it."""
    texts = [found for found, _ in nodes()]
    if row not in texts:
        return False
    return text in texts[len(texts) - texts[::-1].index(row):]


def choose(row, option, what):
    """Opens setup's ROW, its own settings screen, taps OPTION there and goes
    back: True once setup's ROW shows OPTION."""
    wait_for(lambda: tap_last(row), 30, row)
    wait_for(lambda: tap_last(option), 30, f'{option} on the {what} screen')
    time.sleep(2)
    shell('input keyevent KEYCODE_BACK')
    return saved(lambda: row_shows(row, option), what)


def linked_screens(failures):
    """The choices that open their own settings screen, and Make default."""
    print('choices on their own screens, and the default browser', flush=True)
    holders = shell(f'cmd role get-role-holders {BROWSER_ROLE}').split()
    fresh()
    try:
        check(failures, 'startup opens setup', opens_setup())
        for lead in (SYNC_LEAD, TRAFFIC_LEAD, SEARCH_LEAD):
            next_page(lead)
        # Its row's summary is the engine in use, DuckDuckGo by default.
        check(failures, 'the search engine row shows the engine in use',
              row_shows('Search engine', 'DuckDuckGo'))
        check(failures, 'another engine chosen on its screen shows on the way back',
              choose('Search engine', 'Google', 'search engine')
              and shows_text(SEARCH_LEAD))
        next_page('Appearance')
        # Dark recreates the activity: the page must stay.
        check(failures, 'a theme chosen on its screen shows on the way back',
              choose('Theme', 'Dark', 'theme') and shows_text('Address bar'))
        check(failures, 'an address bar position chosen on its screen shows on the way back',
              choose('Address bar', 'Bottom', 'address bar') and shows_text('App icon'))
        for lead in (PASSWORDS_LEAD, PRIVACY_LEAD, HARDENING_INTRO, DEFAULT_LEAD):
            next_page(lead)
        wait_for(lambda: tap_last('Make default'), 30, 'Make default')
        # Android's prompt for the browser role: a choice of browsers, the
        # current default chosen.
        wait_for(lambda: tap_last('tennessine'), 30, "Android's default browser prompt")
        time.sleep(1)
        tap_last('Set as default')
        check(failures, 'Make default makes it the default browser', saved(
            lambda: PACKAGE in shell(f'cmd role get-role-holders {BROWSER_ROLE}'),
            'the browser role'))
        check(failures, 'the page then says it is the default', saved(
            lambda: shows_text('is already your default browser') and shows_text(DEFAULT_LEAD),
            'the note'))
    finally:
        shell(f'cmd role clear-role-holders {BROWSER_ROLE}')
        for holder in holders:
            shell(f'cmd role add-role-holder {BROWSER_ROLE} {holder}')


def main():
    adb('root')
    adb('wait-for-device', timeout=30)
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
        incognito_off(failures)
        incognito_off(failures, window=True)
        restart_resumes(failures)
        linked_screens(failures)
    finally:
        shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
        shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
