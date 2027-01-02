#!/usr/bin/env python3
"""End-to-end test of Firefox add-ons' management, page actions and pinned tabs on Android.
Run on the emulator or an attached device with the browser installed there.

Unpacked add-ons run as the browser starts. One asks for the others with management's getAll(),
get() by Gecko ID and getSelf(), turns a static theme off and on with setEnabled(), which refuses
another add-on, and another one removes itself with uninstallSelf() (zakius/tennessine#165). It
also moves a pinned tab to a second window with tabs.move(), before and behind the pinned tab
there, and finds it pinned in its place (zakius/tennessine#163). It checks a page action in the
address bar with and without a toolbar action (zakius/tennessine#162), and zooms one tab alone with
browserSettings.zoomSiteSpecific off (zakius/dubna#577). With APK, the test installs
that build over the installed one (an x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/firefox_add_ons_test.py [APK]
"""
import argparse
import io
import json
import re
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image

from extensions_test import (COMMAND_LINE, EXTENSIONS, backgrounds, developer_mode, extension_key,
                             restart, write_extension)
from screenshots import PACKAGE, Devtools, adb, shell
from xpi_install_test import screen, shows_text, wait_for

NAMES = ('manager', 'leaver', 'theme')


def gecko_id(name):
    return f'{name}@tennessine.test'


def add_ons(folder):
    """The add-ons in FOLDER, each with a key, so that its ID is known; returns their IDs."""
    ids = {}
    for name in (*NAMES, 'chrome'):
        key, ids[name] = extension_key(folder, name)
        manifest = {
            'manifest_version': 2, 'name': name, 'version': '1.0', 'key': key,
            'browser_specific_settings': {'gecko': {'id': gecko_id(name)}},
        }
        if name == 'chrome':
            del manifest['browser_specific_settings']
            manifest['page_action'] = {'default_title': 'Chrome page action'}
            manifest['background'] = {'scripts': ['background.js']}
            files = {'background.js': 'window.started = true;'}
        elif name == 'theme':
            manifest['theme'] = {'colors': {'frame': '#204060', 'tab_background_text': '#ffffff'}}
            files = {}
        else:
            manifest['background'] = {'scripts': ['background.js']}
            manifest['permissions'] = ['browserSettings', 'management', 'tabs']
            manifest['page_action'] = {'default_title': 'Show page details'}
            if name == 'manager':
                manifest['browser_action'] = {'default_title': 'Toolbar action'}
            files = {'background.js': '''window.clicks = [];
                browser.pageAction.onClicked.addListener(async tab => {
                    clicks.push([tab.id, await browser.permissions.request({})]);
                });''',
                     'page.html': '<!doctype html><title>Page</title>',
                     'popup.html': '<!doctype html><p>Page action popup</p>'}
        write_extension(folder / name, {'manifest.json': json.dumps(manifest), **files})
    return ids


def ask(addon_id, body):
    """What BODY, of an async function, returns in the add-on's background page."""
    target = wait_for(lambda: next((t for t in backgrounds(addon_id)
                                    if t['url'].endswith('/_generated_background_page.html')), None),
                      30, 'the add-on to run')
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
        ['manager', 'extension', 'development', ['browserSettings', 'management', 'tabs']],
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


def page_button(title):
    """The center of TITLE's button, inside the address bar."""
    root = ElementTree.fromstring(screen())
    bar = next((node for node in root.iter()
                if node.get('resource-id', '').endswith(':id/location_bar')), None)
    if bar is None:
        return None
    for node in bar.iter():
        if node.get('content-desc') == title:
            x1, y1, x2, y2 = map(int, re.findall(r'\d+', node.get('bounds')))
            return (x1 + x2) // 2, (y1 + y2) // 2
    return None


def run_page_action(ids):
    # The manager has both actions. The leaver has just a page action.
    manager, leaver = ids['manager'], ids['leaver']
    first, other = ask(manager, """
        const here = await browser.tabs.create({url: "about:blank"});
        const other = await browser.tabs.create({url: "about:blank", active: false});
        return [here.id, other.id];""")
    try:
        wait_for(lambda: ask(manager, f'return (await browser.tabs.get({first})).status === "complete";'),
                 15, 'the first tab to finish navigating')
        ask(ids['chrome'], f'await new Promise(done => chrome.pageAction.show({first}, done));')
        ask(manager, f'await browser.pageAction.show({first});')
        assert ask(manager, f'return browser.pageAction.isShown({{tabId: {first}}});')
        wait_for(lambda: page_button('Show page details'), 10, 'the page action in the address bar')

        assert not page_button('Chrome page action'), 'a Chrome page action got an address bar button'
        for color in ('red', 'blue'):
            title = f'Page details in {color}'
            ask(manager, f"""
                const tabId = {first};
                const ctx = document.createElement('canvas').getContext('2d');
                ctx.fillStyle = "{color}";
                ctx.fillRect(0, 0, 24, 24);
                await browser.pageAction.setIcon({{tabId, imageData: ctx.getImageData(0, 0, 24, 24)}});
                await browser.pageAction.setTitle({{tabId, title: "{title}"}});""")
            center = wait_for(lambda: page_button(title), 10, title)
            image = Image.open(io.BytesIO(adb('exec-out', 'screencap', '-p')))
            pixel = image.convert('RGB').getpixel(center)
            expected = (255, 0, 0) if color == 'red' else (0, 0, 255)
            assert all(abs(a - b) < 20 for a, b in zip(pixel, expected)), (title, pixel)

        ask(manager, f'await browser.tabs.update({other}, {{active: true}});')
        wait_for(lambda: ask(manager, f'return (await browser.tabs.get({other})).active;'),
                 10, 'the other tab to become active')
        other_screen = screen()
        assert 'Page details in blue' not in other_screen and 'Show page details' not in other_screen, \
            'the page action leaked to the other tab'
        ask(manager, f'await browser.tabs.update({first}, {{active: true}});')
        x, y = wait_for(lambda: page_button('Page details in blue'), 10, 'the button on return')

        shell(f'input tap {x} {y}')
        wait_for(lambda: ask(manager, 'return clicks.length;'), 10, 'pageAction.onClicked')
        # As in test_ext_pageAction_onClicked, permissions.request({}) needs a user gesture.
        assert ask(manager, 'return clicks;') == [[first, True]]
        ask(manager, f'await browser.pageAction.setPopup({{tabId: {first}, popup: "popup.html"}});')
        shell(f'input tap {x} {y}')
        wait_for(lambda: shows_text('Page action popup'), 10, 'the page action popup')
        shell('input keyevent KEYCODE_BACK')
        wait_for(lambda: page_button('Page details in blue'), 10, 'the popup to close')
        assert ask(manager, 'return clicks;') == [[first, True]], 'popup also fired onClicked'

        ask(leaver, f'await browser.pageAction.show({first});')
        wait_for(lambda: page_button('Show page details'), 10, 'the standalone page action')
        assert page_button('Page details in blue'), 'the second button replaced the first'
        ask(manager, f'await browser.pageAction.hide({first});')
        assert 'Page details in blue' not in screen(), 'pageAction.hide left the button visible'
        x, y = wait_for(lambda: page_button('Show page details'), 10, 'the remaining page action')
        shell(f'input tap {x} {y}')
        wait_for(lambda: ask(leaver, 'return clicks.length;'), 10, 'standalone pageAction.onClicked')
        assert ask(leaver, 'return clicks;') == [[first, True]]
    finally:
        ask(leaver, f'await browser.tabs.remove([{first}, {other}]);')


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
          // Android closes it a moment later, and a tab opened until then can close with it.
          while ((await browser.windows.getAll()).some(({id}) => id === other.id))
            await new Promise(done => setTimeout(done, 100));
        }""")
    assert found == [[[True, 0, True], [True, 2, True]],
                     [['first', True], ['there', True], ['last', True], ['unpinned', False]]], found


def run_tab_zoom(ids):
    found = ask(ids['manager'], """
        const setting = browser.browserSettings.zoomSiteSpecific;
        const opened = [];
        const loaded = async (id, url) => {
          for (;;) {
            const tab = await browser.tabs.get(id);
            if (tab.status === "complete" && tab.url === url) return;
            await new Promise(done => setTimeout(done, 100));
          }
        };
        const url = browser.runtime.getURL("page.html");
        const open = async () => {
          const {id} = await browser.tabs.create({url, active: false});
          opened.push(id);
          await loaded(id, url);
          return id;
        };
        const ratio = id => {
          const [page] = browser.extension.getViews({type: "tab", tabId: id});
          return page ? page.devicePixelRatio : 0;
        };
        const first = await open(), second = await open();
        // At 100%; the page's zoom is its ratio to this.
        const unzoomed = ratio(first);
        // What getZoom() says and what the pages show, once both are EXPECTED or after 10 s.
        const zooms = async (expected, ...tabs) => {
          for (let tries = 0; ; tries++) {
            const said = await Promise.all(tabs.map(id => browser.tabs.getZoom(id)));
            const shown = tabs.map(id => Math.round(ratio(id) / unzoomed * 100) / 100);
            if (tries === 100 || [said, shown].every(seen => String(seen) === String(expected)))
              return [said, shown];
            await new Promise(done => setTimeout(done, 100));
          }
        };
        const scope = async id => (await browser.tabs.getZoomSettings(id)).scope;
        const seen = [];
        try {
          await browser.tabs.setZoom(first, 2);
          seen.push(await zooms([2, 2], first, second), await scope(first));
          await setting.set({value: false});
          await browser.tabs.setZoom(first, 1.5);
          const third = await open();
          seen.push(await zooms([1.5, 2, 1], first, second, third), await scope(first));
          await browser.tabs.update(first, {url: url + "?next"});
          await loaded(first, url + "?next");
          seen.push(await zooms([1.5], first));
          await setting.clear({});
          seen.push(await zooms([1.5, 2, 1], first, second, third), await scope(first));
          // The tab takes its site's zoom when the user goes to it.
          await browser.tabs.update(first, {active: true});
          seen.push(await zooms([2, 2, 1], first, second, third));
          return seen;
        } finally {
          await setting.clear({});
          await browser.tabs.setZoom(second, 0);
          await browser.tabs.remove(opened);
        }""")
    assert found == [[[2, 2]] * 2, 'per-origin', [[1.5, 2, 1]] * 2, 'per-tab', [[1.5]] * 2,
                     [[1.5, 2, 1]] * 2, 'per-origin', [[2, 2, 1]] * 2], found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    failures = []
    # Chromium multiplies a page's zoom by Android's font size, in getZoom() too. A change of the
    # size recreates the browser's window, so it comes before the browser starts.
    font_scale = shell('settings get system font_scale').strip()
    shell('settings put system font_scale 1.0')
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ids = add_ons(tmp)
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
            for name, step in (('management.getAll, get and getSelf', run_management_read),
                               ("a theme's setEnabled", run_set_enabled),
                               ('page action in the address bar', run_page_action),
                               ('a pinned tab in another window', run_pinned_tab),
                               ("a tab's own zoom", run_tab_zoom),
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
            shell('settings delete system font_scale' if font_scale == 'null'
                  else f'settings put system font_scale {font_scale}')
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
