#!/usr/bin/env python3
"""End-to-end test of Firefox add-ons' `management` and pinned tabs on Android, on the emulator or
an attached device, with the browser installed there.

Unpacked add-ons run as the browser starts. One asks for the others with management's getAll(),
get() by Gecko ID and getSelf(), turns a static theme off and on with setEnabled(), which refuses
another add-on, and another one removes itself with uninstallSelf() (zakius/tennessine#165). It
also moves a pinned tab to a second window with tabs.move(), before and behind the pinned tab
there, and finds it pinned in its place (zakius/tennessine#163). With APK, the test first installs
that build over the installed one (an x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/firefox_add_ons_test.py [APK]
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from extensions_test import (COMMAND_LINE, EXTENSIONS, backgrounds, developer_mode, extension_key,
                             restart, write_extension)
from screenshots import PACKAGE, Devtools, adb, shell
from xpi_install_test import wait_for

NAMES = ('manager', 'leaver', 'theme')


def gecko_id(name):
    return f'{name}@tennessine.test'


def add_ons(folder):
    """The add-ons in FOLDER, each with a key, so that its ID is known; returns their IDs."""
    ids = {}
    for name in NAMES:
        key, ids[name] = extension_key(folder, name)
        manifest = {
            'manifest_version': 2, 'name': name, 'version': '1.0', 'key': key,
            'browser_specific_settings': {'gecko': {'id': gecko_id(name)}},
        }
        if name == 'theme':
            manifest['theme'] = {'colors': {'frame': '#204060', 'tab_background_text': '#ffffff'}}
            files = {}
        else:
            manifest['background'] = {'scripts': ['background.js']}
            manifest['permissions'] = ['management', 'tabs']
            files = {'background.js': 'window.started = true;'}
        write_extension(folder / name, {'manifest.json': json.dumps(manifest), **files})
    return ids


def ask(addon_id, body):
    """What BODY, of an async function, returns in the add-on's background page."""
    target = wait_for(lambda: next(iter(backgrounds(addon_id)), None), 30, 'the add-on to run')
    session = Devtools(target['webSocketDebuggerUrl'])
    try:
        result = session.call('Runtime.evaluate', expression=f'(async () => {{ {body} }})()',
                              awaitPromise=True, returnByValue=True, userGesture=True)
    finally:
        session.close()
    assert 'exceptionDetails' not in result, result['exceptionDetails']
    return result['result'].get('value')


def run_management_read(ids):
    found = ask(ids['manager'], f"""
        const all = await browser.management.getAll();
        const names = {json.dumps(NAMES)};
        const theme = await browser.management.get({json.dumps(gecko_id('theme'))});
        const leaver = await browser.management.get({json.dumps(gecko_id('leaver'))});
        const self = await browser.management.getSelf();
        const unknown = await browser.management.get("nobody@tennessine.test").catch(e => e.message);
        return [all.map(info => info.name).filter(name => names.includes(name)).sort(),
                [theme.name, theme.type, theme.enabled], [leaver.name, leaver.type, leaver.enabled],
                [self.name, self.type, self.installType, self.permissions.sort()], unknown];""")
    assert found == [
        sorted(NAMES), ['theme', 'theme', True], ['leaver', 'extension', True],
        ['manager', 'extension', 'development', ['management', 'tabs']],
        'No such addon nobody@tennessine.test'], found


def run_set_enabled(ids):
    found = ask(ids['manager'], f"""
        const theme = {json.dumps(gecko_id('theme'))};
        const events = [];
        browser.management.onEnabled.addListener(info => events.push("on " + info.name));
        browser.management.onDisabled.addListener(info => events.push("off " + info.name));
        const seen = [];
        for (const enabled of [false, true]) {{
          await browser.management.setEnabled(theme, enabled);
          seen.push((await browser.management.get(theme)).enabled);
        }}
        const refused = await browser.management.setEnabled({json.dumps(gecko_id('leaver'))}, false)
            .catch(e => e.message);
        return [seen, events, refused];""")
    assert found == [[False, True], ['off theme', 'on theme'],
                     'setEnabled can only be used for themes or by addons installed by enterprise policy'], found


def run_uninstall_self(ids):
    ask(ids['manager'], """
        window.uninstalled = new Promise(done =>
            browser.management.onUninstalled.addListener(info => done([info.name, info.type])));""")
    ask(ids['leaver'], 'setTimeout(() => browser.management.uninstallSelf(), 100);')
    found = ask(ids['manager'], 'return window.uninstalled;')
    assert found == ['leaver', 'extension'], found
    wait_for(lambda: not backgrounds(ids['leaver']), 30, 'the add-on to go')


def run_pinned_tab(ids):
    found = ask(ids['manager'], """
        const moved = [];
        for (let i = 0; i < 2; i++)
          moved.push(await browser.tabs.create({url: "about:blank", active: false}));
        const other = await browser.windows.create({url: "about:blank"});
        try {
          const there = other.tabs[0].id;
          await browser.tabs.update(there, {pinned: true});
          await browser.tabs.create({url: "about:blank", windowId: other.id, active: false});
          for (const tab of moved) await browser.tabs.update(tab.id, {pinned: true});
          const answers = [];
          // Before the pinned tab there, then behind it.
          for (const [tab, index] of [[moved[0], 0], [moved[1], 2]]) {
            const [answer] = await browser.tabs.move(tab.id, {windowId: other.id, index});
            answers.push([answer.windowId === other.id, answer.index, answer.pinned]);
          }
          const names = new Map([[moved[0].id, "first"], [there, "there"], [moved[1].id, "last"]]);
          const tabs = await browser.tabs.query({windowId: other.id});
          return [answers, tabs.map(tab => [names.get(tab.id) || "unpinned", tab.pinned])];
        } finally {
          await browser.windows.remove(other.id);
        }""")
    assert found == [[[True, 0, True], [True, 2, True]],
                     [['first', True], ['there', True], ['last', True], ['unpinned', False]]], found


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
        ids = add_ons(tmp)
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        for name in NAMES:
            adb('push', str(tmp / name), f'{EXTENSIONS}/{name}')
        folders = ','.join(f'{EXTENSIONS}/{name}' for name in NAMES)
        (tmp / 'command-line').write_text(f'_ --load-extension={folders}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            # Unpacked extensions run in developer mode only.
            restart()
            for name, step in (('management.getAll, get and getSelf', run_management_read),
                               ("a theme's setEnabled", run_set_enabled),
                               ('a pinned tab in another window', run_pinned_tab),
                               ('uninstallSelf', run_uninstall_self)):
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
