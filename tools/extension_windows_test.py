#!/usr/bin/env python3
"""End-to-end test of the windows an extension opens with windows.create(), on the emulator or a
rooted device, with the browser installed there.

An unpacked Firefox add-on, allowed in incognito, opens windows and closes them in each way they
can go, and the browser has to keep running:
- an incognito window has an incognito tab, also as a popup window, and closes with
  windows.remove(), with its last tab, with its task (a swipe in Recents), and with the add-on's
  popup or page open in it;
- an incognito window that is still opening keeps the incognito profile when the last incognito
  tab elsewhere closes;
- with as many windows as the browser allows, another one fails, also one that sessions.restore()
  opens, and there is room again once one closes;
- an extension that incognito is off for looks for the last focused window and for tab groups, with
  an incognito window or an incognito tab in front;
- a normal window closes, also with the add-on's popup open;
- a normal window comes back from Recents after Android ended the browser in the background.

Usage: tools/extension_windows_test.py [--rounds N] [APK]
  APK: installs that build first (an x86_64 build for the emulator: ./tennessine.py build x64)
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from close_tabs_on_exit_test import task_id
from extensions_test import (COMMAND_LINE, EXTENSIONS, backgrounds, developer_mode, extension_key,
                             extensions_page, pid, restart, start, write_extension)
from screenshots import PACKAGE, Devtools, adb, devtools, shell, tap
from xpi_install_test import open_incognito_tab, tap_text, targets, wait_for

NAME = 'Opener'  # before the others' in the extensions menu, which shows two in a split screen
LIMITS = 5, 20  # the browser's most windows, on a device with little memory and on others
NOT_ALLOWED = 'Browser windows not allowed.'
DATA = f'/data/data/{PACKAGE}'
# tennessine.py puts a *-profile.tar back when the emulator dies.
BACKUP = '/data/local/tmp/extension-windows-test-profile.tar'
LICENSES = 'chrome://credits'  # a page to restore


def add_on(folder):
    """Writes the add-on to FOLDER, with a key, so that its ID is known; returns the ID."""
    key, addon_id = extension_key(folder, 'opener')
    write_extension(folder / 'opener', {
        'manifest.json': json.dumps({
            'manifest_version': 2, 'name': NAME, 'version': '1.0', 'key': key,
            'browser_specific_settings': {'gecko': {'id': 'opener@tennessine.test'}},
            'background': {'scripts': ['background.js']},
            'permissions': ['tabGroups'],
            'browser_action': {'default_title': NAME, 'default_popup': 'page.html'},
        }),
        'background.js': '',
        'page.html': '<!doctype html><title>page</title><p>The add-on\'s page'})
    return addon_id


def chrome_extension(folder):
    """Writes a Chrome extension to FOLDER, which stays off in incognito; returns its ID."""
    key, extension_id = extension_key(folder, 'chrome')
    write_extension(folder / 'chrome', {
        'manifest.json': json.dumps({
            'manifest_version': 2, 'name': 'Without incognito', 'version': '1.0', 'key': key,
            'permissions': ['browsingData', 'sessions'],
            'background': {'scripts': ['background.js']},
        }),
        'background.js': ''})
    return extension_id


def ask(addon_id, body):
    """What BODY, of an async function, returns in the add-on's background page."""
    target = wait_for(lambda: next((t for t in backgrounds(addon_id)
                                    if t['url'].endswith('/_generated_background_page.html')), None),
                      30, 'the add-on to run')
    session = Devtools(target['webSocketDebuggerUrl'])
    try:
        result = session.call('Runtime.evaluate', expression=f'(async () => {{ {body} }})()',
                              awaitPromise=True, returnByValue=True)
    finally:
        session.close()
    assert 'exceptionDetails' not in result, result['exceptionDetails']
    return result['result'].get('value')


def chrome_ask(extension_id, api, *args):
    """What chrome.API(ARGS) gives the Chrome extension, or its error."""
    args = ''.join(f'{json.dumps(arg)}, ' for arg in args)
    return ask(extension_id, f"""return await new Promise(done => chrome.{api}({args}result =>
        done(chrome.runtime.lastError ? chrome.runtime.lastError.message : result)));""")


def allow_in_incognito(addon_id):
    extensions_page('chrome.developerPrivate.updateExtensionConfiguration('
                    f"{{extensionId: '{addon_id}', incognitoAccess: true}})")
    # The browser reloads the add-on with it.
    wait_for(lambda: ask(addon_id, 'return browser.extension.isAllowedIncognitoAccess();'), 30,
             'the add-on with incognito access')


def open_window(addon_id, **options):
    """Opens a window with windows.create(OPTIONS); returns its ID and its tabs."""
    options = {'url': 'about:blank', **options}
    window, tabs = ask(addon_id, f"""
        const {{id}} = await browser.windows.create({json.dumps(options)});
        return [await browser.windows.get(id), await browser.tabs.query({{windowId: id}})];""")
    assert window['incognito'] == options.get('incognito', False), window
    return window['id'], tabs


def wait_closed(addon_id, window_id):
    wait_for(lambda: ask(addon_id, f"""
        return !(await browser.windows.getAll()).some(({{id}}) => id === {window_id});"""),
             15, 'the window to close')


def close(addon_id, window_id):
    ask(addon_id, f'await browser.windows.remove({window_id});')
    wait_closed(addon_id, window_id)


def remove_tasks():
    """Takes the browser's windows out of Recents, where they count towards its limit."""
    for task in re.findall(rf'#(\d+) type=standard A=\d+:{re.escape(PACKAGE)}\b',
                           shell('dumpsys activity recents')):
        shell(f'am stack remove {task}')


def open_popup(addon_id):
    wait_for(lambda: tap(resource_id='extensions_menu_button'), 15, 'the extensions menu button')
    wait_for(lambda: tap_text(NAME), 15, "the add-on's row in the extensions menu")
    wait_for(lambda: any(t['url'].endswith(f'{addon_id}/page.html') for t in targets()), 15,
             "the add-on's popup")


def run_remove(addon_id, _, **options):
    window_id, tabs = open_window(addon_id, incognito=True, **options)
    close(addon_id, window_id)
    assert [tab['incognito'] for tab in tabs] == [True], tabs


def run_popup_window(addon_id, _):
    run_remove(addon_id, _, type='popup')


def run_last_tab(addon_id, _):
    window_id, tabs = open_window(addon_id, incognito=True)
    ask(addon_id, f'await browser.tabs.remove({[tab["id"] for tab in tabs]});')
    wait_closed(addon_id, window_id)


def run_task(addon_id, _):
    window_id, _ = open_window(addon_id, incognito=True)
    shell(f'am stack remove {task_id()}')
    wait_closed(addon_id, window_id)


def run_popup_open(addon_id, _):
    window_id, _ = open_window(addon_id, incognito=True)
    open_popup(addon_id)
    close(addon_id, window_id)


def run_page_open(addon_id, _):
    url = ask(addon_id, 'return browser.runtime.getURL("page.html");')
    window_id, _ = open_window(addon_id, incognito=True, url=url)
    wait_for(lambda: any(t['url'].endswith(f'{addon_id}/page.html') for t in targets()), 15,
             "the add-on's page")
    close(addon_id, window_id)


def run_still_opening(addon_id, _):
    window_id, tabs = open_window(addon_id, incognito=True)
    second = ask(addon_id, f"""
        const opening = browser.windows.create({{incognito: true, url: "about:blank"}});
        await browser.tabs.remove({[tab['id'] for tab in tabs]});
        const {{id}} = await opening;
        return [id, (await browser.tabs.query({{windowId: id}})).map(tab => tab.incognito)];""")
    assert second[1] == [True], second
    close(addon_id, second[0])


def pages():
    return {target['id'] for target in targets() if target['type'] == 'page'}


def run_outside_incognito(addon_id, extension_id):
    """The add-ons ask for windows while an incognito one is in front."""
    def asks():
        last = chrome_ask(extension_id, 'windows.getLastFocused', {})
        assert isinstance(last, dict) and not last['incognito'], last
        # An incognito tab in a normal window is in no window that the add-on sees: an error.
        assert ask(addon_id, 'return browser.tabGroups.query({}).catch(() => []);') == []

    windows = chrome_ask(extension_id, 'windows.getAll', {})
    window_id, _ = open_window(addon_id, incognito=True)
    asks()
    assert len(chrome_ask(extension_id, 'windows.getAll', {})) == len(windows), 'it sees the window'
    close(addon_id, window_id)
    before = pages()
    open_incognito_tab('about:blank')
    asks()
    # The add-ons don't see this tab.
    browser = devtools()
    for page in pages() - before:
        browser.call('Target.closeTarget', targetId=page)
    browser.close()


def run_too_many(addon_id, extension_id):
    # sessions.restore() restores a window only when no closed tab is remembered.
    chrome_ask(extension_id, 'browsingData.removeHistory', {})
    close(addon_id, open_window(addon_id, url=LICENSES)[0])
    wait_for(lambda: 'window' in (chrome_ask(extension_id, 'sessions.getRecentlyClosed', {})
                                  or [{}])[0], 15, 'the closed window')
    opened, error = ask(addon_id, """
        const ids = [];
        try {
          while (ids.length < 21)
            ids.push((await browser.windows.create({incognito: true, url: "about:blank"})).id);
        } catch (error) {
          return [ids, error.message];
        }
        return [ids, 'no limit'];""")
    # One window was open already.
    assert (error, len(opened) + 1) in [(NOT_ALLOWED, limit) for limit in LIMITS], (error, opened)
    restored = chrome_ask(extension_id, 'sessions.restore')
    assert restored == NOT_ALLOWED, f'a window over the limit: {restored}'
    close(addon_id, opened.pop())
    opened.append(open_window(addon_id, incognito=True)[0])
    for window_id in opened:
        close(addon_id, window_id)


def run_normal(addon_id, _):
    window_id, _ = open_window(addon_id)
    open_popup(addon_id)
    close(addon_id, window_id)


def run_back_from_recents(addon_id, _):
    window_id, _ = open_window(addon_id)
    task = task_id()
    shell('input keyevent KEYCODE_HOME')
    time.sleep(2)  # the browser counts as in the background then

    def killed():
        shell(f'am kill {PACKAGE}')
        return not pid()
    wait_for(killed, 15, 'Android to end the browser')
    shell('input keyevent KEYCODE_APP_SWITCH')
    time.sleep(2)
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
    shell(f'input tap {width // 2} {height // 2}')
    wait_for(pid, 15, 'the browser to start')
    wait_for(lambda: backgrounds(addon_id), 30, 'the add-on to run again')
    assert re.search(rf'topResumedActivity=.*{re.escape(PACKAGE)}.* t{task}\b',
                     shell('dumpsys activity activities')), 'the window did not come back'
    shell(f'am stack remove {task}')
    start()  # the browser's own window, which Android ended too


STEPS = {
    'an incognito window': run_remove,
    'an incognito popup window': run_popup_window,
    "an incognito window's last tab": run_last_tab,
    "an incognito window's task": run_task,
    "the add-on's popup in an incognito window": run_popup_open,
    "the add-on's page in an incognito window": run_page_open,
    'an incognito window still opening': run_still_opening,
    'an extension outside incognito': run_outside_incognito,
    'too many windows': run_too_many,
    "a normal window, with the add-on's popup": run_normal,
    'a window back from Recents': run_back_from_recents,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back')
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        addon_id = add_on(tmp)
        extension_id = chrome_extension(tmp)
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        folders = [f'{EXTENSIONS}/opener', f'{EXTENSIONS}/chrome']
        for folder in folders:
            adb('push', str(tmp / Path(folder).name), folder)
        (tmp / 'command-line').write_text(f'_ --load-extension={",".join(folders)}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        remove_tasks()
        shell(f'am force-stop {PACKAGE}; tar -C {DATA} -cf {BACKUP} .')
        try:
            restart()
            developer_mode(True)
            # Unpacked extensions run in developer mode only.
            restart()
            allow_in_incognito(addon_id)
            for name, step in list(STEPS.items()) * args.rounds:
                before = pid()
                try:
                    step(addon_id, extension_id)
                    time.sleep(1)
                    assert pid() and (step is run_back_from_recents or pid() == before), \
                        'the browser crashed'
                    print(f'pass: {name}', flush=True)
                # DevTools exits when a crash closes the connection.
                except (AssertionError, OSError, SystemExit) as error:
                    if pid() != before and step is not run_back_from_recents:
                        error = f'the browser crashed ({error})'
                    failures.append(name)
                    print(f'FAIL: {name}: {error}', flush=True)
                    remove_tasks()
                    shell(f'am force-stop {PACKAGE}')
                    start()
                    allow_in_incognito(addon_id)
        finally:
            shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
            shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
    print(f'{len(failures)} failed: {", ".join(sorted(set(failures)))}' if failures
          else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
