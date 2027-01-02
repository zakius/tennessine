#!/usr/bin/env python3
"""End-to-end test of the extension APIs that differ between Firefox for Android and Firefox on
the desktop, on the emulator or an attached device, with the browser installed there.

Two unpacked extensions with the same code run as the browser starts: a Firefox add-on, which gets
Firefox for Android's behaviour, and a Chrome extension, which has no Gecko ID and keeps
Chromium's, as one from a .crx does. Each asks for a tab's autoDiscardable and tries to change it,
opens a tab without a URL, looks for native messaging, and runs a script in a frame whose ID no
frame can have. With APK, the test first installs that build over the installed one (an x86_64
build for the emulator: ./tennessine.py build x64).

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

FIREFOX = 'firefox'
CHROME = 'chrome'


def write_extensions(folder):
    """Writes both extensions to FOLDER, each with a key, so that its ID is known; returns their
    IDs."""
    ids = {}
    for name in (FIREFOX, CHROME):
        key, ids[name] = extension_key(folder, name)
        manifest = {
            'manifest_version': 2, 'name': name, 'version': '1.0', 'key': key,
            'background': {'scripts': ['background.js']},
            'permissions': ['tabs', 'nativeMessaging', '<all_urls>'],
        }
        if name == FIREFOX:
            manifest['browser_specific_settings'] = {
                'gecko': {'id': 'android-apis@tennessine.test'}}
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
                         attempt(() => chrome.tabs.update(tab.id, {autoDiscardable: false}, () => {}))];
        await new Promise(done => chrome.tabs.remove(tab.id, done));
        return answers;"""
    value, query, update = ask(ids[FIREFOX], body)
    assert value is True, value
    for message in (query, update):
        assert 'Unexpected property "autoDiscardable"' in message, message
    found = ask(ids[CHROME], body)
    assert found == [False, 'accepted', 'accepted'], f'the Chrome extension: {found}'


def run_create_without_url(ids):
    body = """
        const created = await new Promise(done => chrome.tabs.create({}, done));
        let tab;
        for (let i = 0; i < 100; i++) {
          tab = await new Promise(done => chrome.tabs.get(created.id, done));
          if (tab.status === "complete" && tab.url) break;
          await new Promise(done => setTimeout(done, 100));
        }
        await new Promise(done => chrome.tabs.remove(created.id, done));
        return tab.url;"""
    found = ask(ids[FIREFOX], body)
    assert found == 'about:blank', found
    found = ask(ids[CHROME], body)
    assert 'newtab' in found, f'the Chrome extension: {found}'


def run_native_messaging(ids):
    body = """
        const {permissions} = await new Promise(done => chrome.permissions.getAll(done));
        return [typeof chrome.runtime.connectNative, typeof chrome.runtime.sendNativeMessage,
                permissions.includes("nativeMessaging")];"""
    # An extension's details have its warnings in one of two lists, as errors are collected or not.
    warned = {name: extensions_page(
        'new Promise(done => chrome.developerPrivate.getExtensionInfo('
        f'{json.dumps(extension_id)}, info => done(JSON.stringify(info)'
        """.includes("Permission 'nativeMessaging' is unknown"))))""")
        for name, extension_id in ids.items()}
    found = ask(ids[FIREFOX], body)
    assert found == ['undefined', 'undefined', False], found
    found = ask(ids[CHROME], body)
    assert found == ['function', 'function', True], f'the Chrome extension: {found}'
    assert warned == {FIREFOX: True, CHROME: False}, warned


def run_frame_id(ids):
    body = """
        const tab = await new Promise(done =>
            chrome.tabs.create({url: "about:blank", active: false}, done));
        const details = {code: "1", frameId: Number.MAX_SAFE_INTEGER, matchAboutBlank: true};
        try {
          return await new Promise(done => chrome.tabs.executeScript(
              tab.id, details, () => done(["answered", chrome.runtime.lastError?.message])));
        } catch (e) {
          return ["thrown", e.message];
        } finally {
          await new Promise(done => chrome.tabs.remove(tab.id, done));
        }"""
    found = ask(ids[FIREFOX], body)
    assert found == ['answered', 'Invalid frame IDs: [9007199254740991].'], found
    how, message = ask(ids[CHROME], body)
    assert how == 'thrown' and "'frameId'" in message, f'the Chrome extension: {how} {message}'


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
                               ("executeScript's frame ID", run_frame_id)):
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
