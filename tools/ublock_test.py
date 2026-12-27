#!/usr/bin/env python3
"""End-to-end test of the built-in uBlock Origin, on the emulator or a rooted
device, with the browser installed there. Each part starts from a fresh
profile.

  Built in: uBO runs (its background page) and chrome://extensions lists it
  once, as installed by default, without Helium's "Helium component" badge,
  and with no Remove: as in Helium, it can be turned off, not removed.
  Turned off there, it stays off after a restart.
  Renamed prefs: a profile from a release whose uBO prefs had the tennessine.
  prefix, and whose user removed the downloaded uBO, gets it back turned off,
  as before; the values move to the new names.
  Pages: Blink hands uBO's content script each element's class and id names
  (Helium's ublock-selector-tokens), and an element that a script adds with an
  ad's class is hidden. The next page's blocked frames use the process that
  this page's had (dubna/patches/blocked-subframe-process.patch).

With OLD_APK and NEW_APK, the update from a build that downloaded uBO on first
run (tennessine before December 2026; an x86_64 build for the emulator) to
NEW_APK, which builds it in. Each case installs OLD_APK, lets it download uBO,
then installs NEW_APK over it:

  Kept: the downloaded copy becomes the built-in one, once: what it stored is
  still there, and its folder under Extensions goes.
  Turned off: it stays off.
  Removed: it comes back, turned off.

The test saves the profile first and puts it back at the end. It grants the
browser the notification permission. It leaves NEW_APK installed, or the
installed build if none is given.

Usage: tools/ublock_test.py [OLD_APK NEW_APK]
"""
import argparse
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

from screenshots import (DATA, DEVTOOLS_PORT, PACKAGE, UBLOCK, Devtools, adb, devtools,
                         finish_setup, shell)
from xpi_install_test import background, tap_text, targets, wait_for

BACKUP = '/data/local/tmp/ublock-test-profile.tar'
PROFILE = f'{DATA}/app_chrome/Default'
# ManifestLocation: what the browser downloaded was kInternal; built in,
# kComponent.
INTERNAL, COMPONENT = 1, 5
MARKER = {'ublockTest': 'kept'}


def start():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    wait_for(targets, 60, 'DevTools')


def stop():
    shell(f'am force-stop {PACKAGE}')


def wipe():
    """A fresh profile, with setup finished; see traffic_test.py's wipe()."""
    shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
    finish_setup()


def evaluate(target, expression):
    """EXPRESSION's value in TARGET, awaited, as JSON."""
    session = Devtools(target['webSocketDebuggerUrl'])
    try:
        result = session.call('Runtime.evaluate', expression=expression, awaitPromise=True,
                              returnByValue=True, userGesture=True)
    finally:
        session.close()
    if 'exceptionDetails' in result:
        raise AssertionError(f'{expression}: {result["exceptionDetails"]}')
    return result['result'].get('value')


def extensions_page():
    """Open chrome://extensions in its own tab. The first page in the
    DevTools list may be a background tab with no running renderer."""
    def find_page(target_id=None):
        return next((t for t in targets() if t['type'] == 'page'
                     and t['url'].startswith('chrome://extensions/')
                     and (target_id is None or t['id'] == target_id)), None)

    page = find_page()
    if not page:
        browser = devtools()
        try:
            target_id = browser.call('Target.createTarget', url='chrome://extensions/')['targetId']
        finally:
            browser.close()
        page = wait_for(lambda: find_page(target_id), 30, 'chrome://extensions')

    def loaded():
        # DevTools can list the requested URL before navigation commits.
        try:
            return evaluate(page, 'document.readyState === "complete" && !!chrome.developerPrivate')
        except TimeoutError:
            return False
    wait_for(loaded, 30, 'chrome://extensions to load')
    return page


def listed():
    """uBO's entries on chrome://extensions, as developerPrivate gives them."""
    infos = evaluate(extensions_page(), 'chrome.developerPrivate.getExtensionsInfo('
                     '{includeDisabled: true, includeTerminated: true})')
    return [info for info in infos if info['id'] == UBLOCK]


def entry(extension_id=UBLOCK):
    """An extension's prefs as the browser last saved them (it waits up to
    10 s), None if it has none or hasn't saved any yet."""
    text = shell(f"cat '{PROFILE}/Preferences' 2>/dev/null || true")
    prefs = json.loads(text) if text.strip() else {}
    return prefs.get('extensions', {}).get('settings', {}).get(extension_id)


def location():
    return (entry() or {}).get('location')


def located(where):
    """Whether uBO's prefs say WHERE, once the browser saves them."""
    try:
        return wait_for(lambda: location() == where, 30, f'location {where}')
    except AssertionError:
        return False


def eventually(check, what):
    """Whether CHECK holds within 30 s, or longer after a slow start (wait_for)."""
    try:
        return bool(wait_for(check, 30, what))
    except AssertionError:
        return False


def runs():
    return background(UBLOCK) is not None


def check(failures, what, ok):
    print(f'  {"ok  " if ok else "FAIL"} {what}', flush=True)
    if not ok:
        failures.append(what)


def turn_off():
    """As chrome://extensions' toggle does, then waits until the browser saves
    it: the test stops the browser in ways that lose what it hasn't."""
    evaluate(extensions_page(), f"chrome.management.setEnabled('{UBLOCK}', false)")
    wait_for(lambda: (entry() or {}).get('disable_reasons'), 30, 'the browser to save it')


def remove_refused():
    """Whether chrome.management.uninstall, which chrome://extensions' Remove
    calls, fails, as for Helium's other components."""
    error = evaluate(extensions_page(), f"chrome.management.uninstall('{UBLOCK}')"
                     ".then(() => '', error => error.message)")
    return bool(error)


def remove():
    """As chrome://extensions' Remove button does, through its dialog, then
    waits until the browser saves it: the downloaded copy had one."""
    evaluate(extensions_page(), f"void chrome.management.uninstall('{UBLOCK}')")
    wait_for(lambda: tap_text('Remove'), 30, 'the Remove dialog')
    wait_for(lambda: not runs(), 30, 'uBO to go')
    wait_for(lambda: entry() is None, 30, 'the browser to save it')


def restart():
    stop()
    start()
    # Long enough for uBO to load, or not.
    time.sleep(10)


def built_in(failures):
    print('built in', flush=True)
    wipe()
    start()
    wait_for(runs, 60, 'uBO runs on a fresh profile')
    entries = listed()
    check(failures, 'chrome://extensions lists it once', len(entries) == 1)
    check(failures, 'built in', located(COMPONENT))
    check(failures, 'chrome://extensions has no Remove for it',
          entries[0].get('mustRemainInstalled') is True)
    check(failures, "installed by default, without Helium's badge",
          entries[0].get('location') == 'INSTALLED_BY_DEFAULT'
          and 'locationText' not in entries[0])
    check(failures, 'removing it fails', remove_refused())
    check(failures, 'it still runs', runs())
    turn_off()
    restart()
    check(failures, 'turned off, it stays off after a restart',
          not runs() and listed()[0]['state'] == 'DISABLED')
    evaluate(extensions_page(), f"chrome.management.setEnabled('{UBLOCK}', true)")
    wait_for(runs, 30, 'turned on again, it runs')


def renamed_prefs(failures):
    print('renamed prefs', flush=True)
    wipe()
    # An earlier release's names: it had loaded uBO, which the user then
    # removed, so the profile has no extension prefs for it.
    old = {'installed_version': '1.0'}
    uid = shell(f'stat -c %u {DATA}').strip()
    shell(f'mkdir -p -m 771 {PROFILE}')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, 'Preferences')
        path.write_text(json.dumps({'tennessine': {'ublock': old}}))
        adb('push', str(path), f'{PROFILE}/Preferences')
    shell(f"chmod 600 '{PROFILE}/Preferences'; chown -R {uid}:{uid} {DATA}/app_chrome;"
          f' chcon -R "$(stat -c %C {DATA})" {DATA}/app_chrome')
    start()
    check(failures, 'it comes back turned off', located(COMPONENT)
          and eventually(lambda: listed()[0]['state'] == 'DISABLED', 'uBO off'))

    def moved():
        prefs = json.loads(shell(f"cat '{PROFILE}/Preferences'"))
        return (not prefs.get('tennessine', {}).get('ublock')
                and prefs.get('ublock', {}).get('installed_version') not in (None, '1.0'))
    check(failures, 'the prefs have their new names', eventually(moved, 'the new names'))


def downloaded(old_apk):
    """A fresh profile on OLD_APK, which downloads uBO on first run."""
    adb('install', '-r', '-d', old_apk)
    wipe()
    start()
    wait_for(runs, 120, 'the downloaded uBO')
    if not located(INTERNAL):
        raise AssertionError(f'{old_apk} did not download uBO: location {location()}')


def update(new_apk):
    stop()
    adb('install', '-r', new_apk)
    start()


def migrated(failures, old_apk, new_apk):
    print('update from the downloaded copy: kept', flush=True)
    downloaded(old_apk)
    evaluate(background(UBLOCK), f'chrome.storage.local.set({json.dumps(MARKER)})')
    update(new_apk)
    wait_for(runs, 60, 'uBO runs')
    check(failures, 'built in', located(COMPONENT))
    check(failures, 'chrome://extensions lists it once', len(listed()) == 1)
    stored = evaluate(background(UBLOCK), f'chrome.storage.local.get({json.dumps(list(MARKER))})')
    check(failures, 'what it stored is still there', stored == MARKER)
    # The garbage collector runs 30 s after startup.
    gone = lambda: not shell(f"ls '{PROFILE}/Extensions/{UBLOCK}' 2>/dev/null || true").strip()
    check(failures, 'the downloaded copy\'s folder goes',
          bool(wait_for(gone, 90, 'the old folder to go')))

    print('update from the downloaded copy: turned off', flush=True)
    downloaded(old_apk)
    turn_off()
    update(new_apk)
    time.sleep(10)
    entries = listed()
    check(failures, 'it stays off', not runs() and len(entries) == 1
          and entries[0]['state'] == 'DISABLED' and located(COMPONENT))

    print('update from the downloaded copy: removed', flush=True)
    downloaded(old_apk)
    remove()
    update(new_apk)
    time.sleep(10)
    entries = listed()
    check(failures, 'it comes back, turned off', not runs() and len(entries) == 1
          and entries[0]['state'] == 'DISABLED' and located(COMPONENT))


class Page(http.server.BaseHTTPRequestHandler):
    """A page with a frame that uBO blocks. The script's no-store response keeps
    the page out of the back/forward cache, where it would keep its processes
    by itself."""

    def do_GET(self):
        body = b'data' if self.path == '/data' else (
            f'<!doctype html><title>{self.path[1:]}</title>'
            f'<iframe src="https://ad.doubleclick.net/adi{self.path}"></iframe>'
            "<script>fetch('/data').then(data => data.text())"
            '.then(() => document.title += " done")</script>').encode()
        self.send_response(200)
        for name, value in (('Content-Type', 'text/html'), ('Cache-Control', 'no-store'),
                            ('Content-Length', str(len(body)))):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def filters():
    """Whether uBO has its lists. It restarts itself on its first launch, so an
    evaluation can meet a page that goes away: Devtools then exits."""
    ubo = background(UBLOCK)
    try:
        return bool(ubo) and evaluate(ubo, 'self.µBlock?.readyToFilter')
    except (OSError, AssertionError, SystemExit):
        return False


def frame(path):
    """The blocked frame of the page at PATH. /json/list leaves frames out."""
    browser = devtools()
    try:
        return next((target for target in browser.call('Target.getTargets')['targetInfos']
                     if target['type'] == 'iframe' and target['url'].endswith(f'/adi{path}')), None)
    finally:
        browser.close()


def pages(failures):
    print('pages', flush=True)
    wipe()
    start()
    wait_for(filters, 60, 'uBO to filter')
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    adb('reverse', f'tcp:{port}', f'tcp:{port}')
    tab = Devtools(wait_for(lambda: [t for t in targets() if t['type'] == 'page'], 30,
                            'a tab')[0]['webSocketDebuggerUrl'])

    def run(expression, **options):
        return tab.call('Runtime.evaluate', expression=expression, returnByValue=True,
                        **options)['result'].get('value')

    def frame_process(path):
        """Opens the page at PATH, and names the process of its blocked frame:
        each renderer has one isolate for its pages."""
        # EasyList hides nothing by class on localhost itself.
        tab.call('Page.navigate', url=f'http://page.localhost:{port}{path}')
        wait_for(lambda: run('document.title') == f'{path[1:]} done', 30, path)
        target = wait_for(lambda: frame(path), 30, f"{path}'s blocked frame")
        session = Devtools(f'ws://127.0.0.1:{DEVTOOLS_PORT}/devtools/page/{target["targetId"]}')
        try:
            return session.call('Runtime.getIsolateId')['id']
        finally:
            session.close()

    try:
        first = frame_process('/first')
        check(failures, "the next page's blocked frame uses the same process",
              frame_process('/second') == first)
        tab.call('Runtime.enable')
        worlds = [event['params']['context'] for event in tab.events
                  if event['method'] == 'Runtime.executionContextCreated']
        world = [w['id'] for w in worlds if w['origin'] == f'chrome-extension://{UBLOCK}'][-1]
        check(failures, "Blink hands uBO the page's class and id names",
              run('typeof heliumObserveSelectorTokens', contextId=world) == 'function')
        run("document.body.insertAdjacentHTML('beforeend',"
            " '<section><p class=\"sponsored-ad\">ad</p><p class=text>text</p></section>')")
        shown = "getComputedStyle(document.querySelector('{}')).display".format
        check(failures, 'an ad that a script adds is hidden',
              eventually(lambda: run(shown('.sponsored-ad')) == 'none', 'the ad to go'))
        check(failures, 'the text beside it shows', run(shown('.text')) == 'block')
    finally:
        tab.close()
        adb('reverse', '--remove', f'tcp:{port}')
        server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apks', nargs='*', metavar='OLD_APK NEW_APK')
    args = parser.parse_args()
    if len(args.apks) not in (0, 2):
        parser.error('give both OLD_APK and NEW_APK, or neither')
    adb('root')
    adb('wait-for-device', timeout=30)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back; see'
                 ' traffic_test.py for how to restore it.')
    if args.apks:
        adb('install', '-r', args.apks[1])
    stop()
    # Without it, a fresh profile asks for it in a sheet that hides the Remove dialog.
    shell(f'pm grant {PACKAGE} android.permission.POST_NOTIFICATIONS')
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    failures = []
    try:
        built_in(failures)
        renamed_prefs(failures)
        pages(failures)
        if args.apks:
            migrated(failures, *args.apks)
    finally:
        if args.apks:
            stop()
            adb('install', '-r', args.apks[1])
        wipe()
        shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
