#!/usr/bin/env python3
"""End-to-end test of the extension APIs that differ between Firefox for Android and Firefox on
the desktop, on the emulator or an attached device, with the browser installed there.

Two unpacked extensions with the same code run as the browser starts: a Firefox add-on, which gets
Firefox for Android's behaviour, and a Chrome extension, which has no Gecko ID and keeps
Chromium's, as one from a .crx does. Each asks for a tab's autoDiscardable and tries to change it,
opens a tab without a URL and looks for native messaging. A second Firefox add-on has native
messaging among its optional permissions and asks for it together with another one. With APK, the
test first installs that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/firefox_android_apis_test.py [APK]
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from extensions_test import (COMMAND_LINE, EXTENSIONS, developer_mode, extension_key,
                             extensions_page, restart, write_extension)
from firefox_add_ons_test import ask
from screenshots import PACKAGE, adb, shell
from xpi_install_test import tap_text, wait_for

FIREFOX = 'firefox'
CHROME = 'chrome'
# The Firefox add-on with optional native messaging.
ASKS_LATER = 'asks-later'


def write_extensions(folder):
    """Writes the extensions to FOLDER, each with a key, so that its ID is known; returns their
    IDs."""
    ids = {}
    for name in (FIREFOX, CHROME, ASKS_LATER):
        key, ids[name] = extension_key(folder, name)
        manifest = {
            'manifest_version': 2, 'name': name, 'version': '1.0', 'key': key,
            'background': {'scripts': ['background.js']},
            'permissions': ['tabs', 'nativeMessaging', '<all_urls>'],
        }
        if name != CHROME:
            manifest['browser_specific_settings'] = {'gecko': {'id': f'{name}@tennessine.test'}}
        if name == ASKS_LATER:
            manifest['permissions'] = []
            manifest['optional_permissions'] = ['clipboardRead', 'nativeMessaging']
        write_extension(folder / name, {'manifest.json': json.dumps(manifest),
                                        'background.js': 'window.started = true;'})
    return ids


def run_auto_discardable(ids):
    body = """
        const tab = await new Promise(done =>
            chrome.tabs.create({url: "about:blank", active: false}, done));
        const attempt = call => { try { call(); return "accepted"; } catch (e) { return e.message; } };
        const answers = [tab.autoDiscardable,
                         attempt(() => chrome.tabs.query({autoDiscardable: true}, () => {})),
                         attempt(() => chrome.tabs.update(tab.id, {autoDiscardable: false}, () => {})),
                         attempt(() => chrome.tabs.update({autoDiscardable: false}, () => {})),
                         attempt(() => chrome.tabs.query({autoDiscardable: undefined}, () => {})),
                         attempt(() => chrome.tabs.query({autoDiscardable: null}, () => {}))];
        await new Promise(done => chrome.tabs.remove(tab.id, done));
        return answers;"""
    value, *messages = ask(ids[FIREFOX], body)
    messages.append(ask(ids[FIREFOX], '''
        try { await browser.tabs.query({autoDiscardable: "yes"}); return "accepted"; }
        catch (e) { return e.message; }'''))
    assert value is True, value
    for message in messages:
        assert 'Unexpected property "autoDiscardable"' in message, messages
    found = ask(ids[CHROME], body)
    assert found == [False] + ['accepted'] * 5, f'the Chrome extension: {found}'


def run_create_without_url(ids):
    body = """
        const created = await new Promise(done => chrome.tabs.create({}, done));
        let tab;
        for (let i = 0; i < 100; i++) {
          tab = await new Promise(done => chrome.tabs.get(created.id, done));
          if (tab.status === "complete" && tab.url && !tab.pendingUrl) break;
          await new Promise(done => setTimeout(done, 100));
        }
        await new Promise(done => chrome.tabs.remove(created.id, done));
        return [tab.url, tab.pendingUrl ?? null];"""
    found = ask(ids[FIREFOX], body)
    assert found == ['about:blank', None], found
    found = ask(ids[CHROME], body)
    assert 'newtab' in found[0], f'the Chrome extension: {found}'


def run_native_messaging(ids):
    body = """
        const {permissions} = await new Promise(done => chrome.permissions.getAll(done));
        return [typeof chrome.runtime.connectNative, typeof chrome.runtime.sendNativeMessage,
                permissions.includes("nativeMessaging")];"""
    # Chromium collects the warnings of an extension from the command line only when asked to, and
    # as it loads. It then keeps them as errors.
    for extension_id in ids.values():
        extensions_page(f"""(async () => {{
            const id = {json.dumps(extension_id)};
            await new Promise(done => chrome.developerPrivate.updateExtensionConfiguration(
                {{extensionId: id, errorCollection: true}}, done));
            await new Promise(done => chrome.developerPrivate.reload(
                id, {{failQuietly: true}}, done));
        }})()""")
    warnings = {name: extensions_page(
        'new Promise(done => chrome.developerPrivate.getExtensionInfo('
        f'{json.dumps(extension_id)}, info => done('
        'info.manifestErrors.map(error => error.message))))')
        for name, extension_id in ids.items()}
    warned = {name: any("Permission 'nativeMessaging' is unknown" in text for text in texts)
              for name, texts in warnings.items()}
    found = ask(ids[FIREFOX], body)
    assert found == ['undefined', 'undefined', False], found
    found = ask(ids[CHROME], body)
    assert found == ['function', 'function', True], f'the Chrome extension: {found}'
    assert warned == {FIREFOX: True, CHROME: False, ASKS_LATER: False}, warnings


def run_optional_native_messaging(ids):
    started = ask(ids[ASKS_LATER], """
        window.answer = browser.permissions.request(
            {permissions: ["clipboardRead", "nativeMessaging"]}).catch(e => e.message);
        const waits = new Promise(done => setTimeout(done, 2000, "waits for the user"));
        return Promise.race([window.answer, waits]);""")
    assert started == 'waits for the user', started
    wait_for(lambda: tap_text('Allow'), 30, 'Allow')
    found = ask(ids[ASKS_LATER], """
        const granted = await window.answer;
        const {permissions} = await browser.permissions.getAll();
        return [granted, permissions.sort(), typeof browser.runtime.connectNative];""")
    assert found == [True, ['clipboardRead', 'nativeMessaging'], 'function'], found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ids = write_extensions(tmp)
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        for name in ids:
            adb('push', str(tmp / name), f'{EXTENSIONS}/{name}')
        folders = ','.join(f'{EXTENSIONS}/{name}' for name in ids)
        (tmp / 'command-line').write_text(f'_ --load-extension={folders}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            # Unpacked extensions run in developer mode only.
            restart()
            for name, step in (("a tab's autoDiscardable", run_auto_discardable),
                               ('tabs.create without a URL', run_create_without_url),
                               ('native messaging', run_native_messaging),
                               ('optional native messaging', run_optional_native_messaging)):
                try:
                    step(ids)
                    print(f'pass: {name}', flush=True)
                except AssertionError as error:
                    failures.append(name)
                    print(f'FAIL: {name}: {error}', flush=True)
        finally:
            developer_mode(was_developer_mode)
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'am force-stop {PACKAGE}')
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
