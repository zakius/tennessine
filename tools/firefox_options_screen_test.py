#!/usr/bin/env python3
"""End-to-end test of the screen of a Firefox add-on's options page, on the emulator or an attached
device, with the browser installed there.

As in Firefox for Android, an options page without open_in_tab opens in a screen of its own, from
runtime.openOptionsPage() and from the settings button in chrome://extensions. Back, the toolbar's
arrow, window.close() and turning the add-on off or removing it close it, and the user's page
behind it, private ones too, is as it was. Only the add-on's own pages show under its name: a
website, an empty document and another extension's page don't, also while one loads or Android
restores it. To the add-on the page is a tab that isn't active. A Chrome extension has the screen's
window as its current one, as it has any window in front. The screen keeps what was typed when the
device turns, resizes for the keyboard, opens the file picker and follows links. Two controls open
their options in a tab, as before: a Firefox add-on with open_in_tab, and a Chrome extension with
the first one's code, which has no Gecko ID, as one from a .crx has none. With APK, the test first
installs that build over the installed one (an x86_64 build for the emulator: ./tennessine.py build
x64).

Usage: tools/firefox_options_screen_test.py [APK]
"""
import argparse
import html
import http.server
import json
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from extensions_test import (COMMAND_LINE, EXTENSIONS, developer_mode, evaluate, extension_key,
                             pid, restart, start, write_extension)
from screenshots import PACKAGE, Devtools, adb, devtools, shell, tap
from xpi_install_test import open_incognito_tab, screen, serve, targets, wait_for

SCREEN = 'Options screen'
IN_TAB = 'Options in a tab'
CHROME = 'Options of Chrome'
BACKGROUND = '_generated_background_page.html'

OPTIONS = '''<!DOCTYPE html><meta name="viewport" content="width=device-width">
<style>* { box-sizing: border-box } body { margin: 0 } input { display: block; width: 100%;
height: 40vh }</style>
<input id="text"><input id="file" type="file"><a target="_blank" href="more.html">more</a>
<script src="options.js"></script>'''
OPTIONS_SCRIPT = '''
chrome.runtime.sendMessage("loaded", answer => { window.answer = answer; });
window.port = chrome.runtime.connect();
window.port.onMessage.addListener(message => { window.portMessage = message; });'''
BACKGROUND_SCRIPT = '''
window.activated = [];
chrome.tabs.onActivated.addListener(({tabId}) => activated.push(tabId));
chrome.tabs.onHighlighted.addListener(({tabIds}) => activated.push(...tabIds));
chrome.runtime.onMessage.addListener((message, sender, answer) => {
  window.sender = sender;
  answer("hello");
});
chrome.runtime.onConnect.addListener(port => port.postMessage("connected"));'''


def write_extensions(folder):
    """Writes the extensions to FOLDER, each with a key, so that its ID is known; returns their
    IDs by name."""
    ids = {}
    for number, name in enumerate((SCREEN, IN_TAB, CHROME)):
        key, ids[name] = extension_key(folder, f'options{number}')
        manifest = {
            'manifest_version': 2, 'name': name, 'version': '1.0', 'key': key,
            'background': {'scripts': ['background.js']}, 'permissions': ['tabs'],
            'options_ui': {'page': 'options.html', 'open_in_tab': name == IN_TAB},
        }
        if name != CHROME:
            manifest['browser_specific_settings'] = {
                'gecko': {'id': f'options{number}@tennessine.test'}}
        write_extension(folder / f'options{number}', {
            'manifest.json': json.dumps(manifest), 'background.js': BACKGROUND_SCRIPT,
            'options.html': OPTIONS, 'options.js': OPTIONS_SCRIPT,
            'more.html': '<!DOCTYPE html>more'})
    return ids


def pages(extension_id, page):
    return [t for t in targets() if t['url'] == f'chrome-extension://{extension_id}/{page}']


def run(extension_id, page, body):
    """What BODY, of an async function, returns in the extension's PAGE, as after a tap there."""
    target = wait_for(lambda: next(iter(pages(extension_id, page)), None), 30, page)
    session = Devtools(target['webSocketDebuggerUrl'])
    try:
        result = session.call('Runtime.evaluate', expression=f'(async () => {{ {body} }})()',
                              awaitPromise=True, returnByValue=True, userGesture=True)
    finally:
        session.close()
    assert 'exceptionDetails' not in result, result['exceptionDetails']
    return result['result'].get('value')


def front():
    """The activity in front. Android 12 lists mResumedActivity, 16 topResumedActivity."""
    return shell('dumpsys activity activities | grep ResumedActivity || true')


def screen_shown():
    return 'CustomTabActivity' in front()


def toolbar(name):
    """The text of the toolbar's title_bar or url_bar; None if it doesn't show."""
    for node in re.findall(r'<node [^>]*>', screen()):
        if f'resource-id="{PACKAGE}:id/{name}"' in node:
            return html.unescape(re.search(r' text="([^"]*)"', node)[1])
    return None


def back():
    shell('input keyevent KEYCODE_BACK')


def tap_page(height):
    """Taps the page at HEIGHT, a fraction of the screen's: its fields are as high as 40% of it."""
    size = tuple(map(int, re.findall(r'(\d+)x(\d+)', shell('wm size'))[-1]))
    shell(f'input tap {size[0] // 2} {int(size[1] * height)}')


class OnceHandler(http.server.BaseHTTPRequestHandler):
    """Answers the first request of each path, and leaves the later ones waiting."""
    seen = set()

    def do_GET(self):
        if self.path in self.seen or self.path.startswith('/never'):
            time.sleep(300)
            return
        self.seen.add(self.path)
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(b'<!DOCTYPE html><title>Once</title>A website')

    def log_message(self, *args):
        pass


class Test:
    def __init__(self, ids, url, slow_url):
        self.ids = ids
        self.url = url
        self.slow_url = slow_url
        self.addon = ids[SCREEN]

    def open_user_page(self):
        """A website in a new tab, marked, so that a reload shows."""
        while screen_shown():
            back()
            time.sleep(2)
        self.url = self.url.split('#')[0] + f'#{time.monotonic_ns()}'
        self.tab, events = run(self.addon, BACKGROUND, f"""
            while (!window.activated)  // the add-on still starts
              await new Promise(done => setTimeout(done, 100));
            window.activated.length = 0;
            const tab = await browser.tabs.create({{url: {json.dumps(self.url)}}});
            while ((await browser.tabs.get(tab.id)).status !== "complete")
              await new Promise(done => setTimeout(done, 100));
            let events = 0;
            do {{
              events += window.activated.length;
              window.activated.length = 0;
              await new Promise(done => setTimeout(done, 1000));
            }} while (window.activated.length);
            return [tab.id, events];""")
        # A known bug, older than the options screen, which firefox/test_ext_options_ui.py
        # fails on. Its late events would count as the options screen's.
        if events > 2:
            print(f'  known bug: {events} onActivated and onHighlighted for a new tab, not 2')
        evaluate(self.user_page(), 'window.marked = true')

    def user_page(self):
        return wait_for(lambda: next((t for t in targets() if t['url'] == self.url), None), 30,
                        "the user's page")

    def check_back_on_user_page(self):
        wait_for(lambda: not screen_shown(), 20, 'the screen to close')
        wait_for(lambda: not pages(self.addon, 'options.html'), 20, 'the options page to close')
        assert PACKAGE in front(), front()
        found = evaluate(self.user_page(), '[window.marked, document.visibilityState]')
        assert found == [True, 'visible'], f"the user's page: {found}"

    def open_screen(self):
        self.open_user_page()
        run(self.addon, BACKGROUND, 'await browser.runtime.openOptionsPage();')
        self.wait_screen()

    def wait_screen(self):
        wait_for(screen_shown, 30, 'the screen')
        wait_for(lambda: pages(self.addon, 'options.html'), 30, 'the options page')
        run(self.addon, 'options.html',
            'while (!window.portMessage) await new Promise(done => setTimeout(done, 100));')

    def wait_options_toolbar(self):
        wait_for(lambda: toolbar('title_bar') == SCREEN and not toolbar('url_bar'), 20,
                 "the add-on's name without an address")

    def run_from_the_api(self):
        self.open_user_page()
        # The second call comes while the screen opens, and the third once it is open.
        opens = 'await browser.runtime.openOptionsPage();'
        run(self.addon, BACKGROUND, opens * 2)
        self.wait_screen()
        self.wait_options_toolbar()
        run(self.addon, BACKGROUND, opens)
        time.sleep(3)
        assert len(pages(self.addon, 'options.html')) == 1, pages(self.addon, 'options.html')
        assert 'content-desc="Back"' in screen(), 'no button named Back'
        assert tap(resource_id='close_button'), 'no back button'
        self.check_back_on_user_page()
        # After a link to another page, a call shows the options again.
        self.open_screen()
        run(self.addon, 'options.html', 'setTimeout(() => { location.href = "more.html"; });')
        wait_for(lambda: pages(self.addon, 'more.html'), 20, 'the other page')
        run(self.addon, BACKGROUND, opens)
        wait_for(lambda: not pages(self.addon, 'more.html'), 20, 'the other page to close')
        self.wait_screen()
        back()
        self.check_back_on_user_page()

    def run_foreign_pages(self):
        """Pages that aren't the add-on's own don't show under its name."""
        def check(what, address):
            wait_for(lambda: address in (toolbar('url_bar') or ''), 20, f'the address of {what}')
            assert toolbar('title_bar') != SCREEN, f"{what} shows under the add-on's name"

        self.open_screen()
        site = f'{self.url.split("#")[0]}?in-the-screen'
        run(self.addon, 'options.html', f'setTimeout(() => {{ location.href = "{site}"; }});')
        website = wait_for(lambda: next((t for t in targets() if t['url'] == site), None), 20,
                           'the website')
        check('a website', '127.0.0.1')
        session = Devtools(website['webSocketDebuggerUrl'])
        session.call('Runtime.evaluate', userGesture=True, expression=f"""
            const empty = window.open("");
            empty.document.write("<title>{SCREEN}</title>An empty document");""")
        session.close()
        # DevTools lists it by its title, which is the add-on's name.
        wait_for(lambda: any(t['title'] == SCREEN for t in targets()), 20, 'the empty document')
        time.sleep(3)
        assert toolbar('title_bar') != SCREEN, "an empty document shows under the add-on's name"
        back()
        check('a website after the empty document', '127.0.0.1')
        back()
        self.wait_options_toolbar()

        # A page that the add-on doesn't have shows the browser's error, and the options open again.
        run(self.addon, 'options.html', 'setTimeout(() => { location.href = "missing.html"; });')
        check("the add-on's missing page", self.addon[:10])
        run(self.addon, BACKGROUND, 'await browser.runtime.openOptionsPage();')
        self.wait_screen()
        self.wait_options_toolbar()

        other = self.ids[CHROME]
        run(other, BACKGROUND, """
            const [tab] = await new Promise(done =>
                chrome.tabs.query({windowType: "popup"}, done));
            await new Promise(done => chrome.tabs.update(
                tab.id, {url: chrome.runtime.getURL("more.html")}, done));""")
        wait_for(lambda: pages(other, 'more.html'), 20, "the other extension's page")
        check("another extension's page", other[:10])

        # A page that has not answered yet, in a tab that another extension opens in the screen and
        # activates. It stays behind the options page. Then that page's tab closes.
        self.open_screen()
        self.wait_options_toolbar()
        options = run(other, BACKGROUND, f"""
            const [tab] = await new Promise(done =>
                chrome.tabs.query({{windowType: "popup"}}, done));
            const loading = await new Promise(done => chrome.tabs.create(
                {{windowId: tab.windowId, url: "{self.slow_url}/never"}}, done));
            await new Promise(done => chrome.tabs.update(loading.id, {{active: true}}, done));
            return tab.id;""")
        time.sleep(3)
        if toolbar('title_bar') == SCREEN:
            visible = run(self.addon, 'options.html', 'return document.visibilityState;')
            assert visible == 'visible', "a page that still loads shows under the add-on's name"
        run(other, BACKGROUND, f'await new Promise(done => chrome.tabs.remove({options}, done));')
        wait_for(lambda: not pages(self.addon, 'options.html'), 20, 'the options page to close')
        time.sleep(3)
        assert not screen_shown() or toolbar('title_bar') != SCREEN, \
            "a page that still loads shows under the add-on's name once the options are closed"

    def run_restored_website(self):
        """Android ends the browser behind the screen and starts it again, with a website in the
        screen that doesn't answer any more."""
        self.open_screen()
        site = f'{self.slow_url}/once{time.monotonic_ns()}'
        run(self.addon, 'options.html', f'setTimeout(() => {{ location.href = "{site}"; }});')
        wait_for(lambda: any(t['title'] == 'Once' for t in targets()), 20, 'the website')
        shell('input keyevent KEYCODE_HOME')
        time.sleep(5)  # the browser saves its tabs
        first = pid()
        shell(f'am kill {PACKAGE}')
        wait_for(lambda: pid() != first, 20, 'the browser to end')
        start()
        if not screen_shown():
            print('  Android did not restore the screen')
            return
        wait_for(lambda: '127.0.0.1' in (toolbar('url_bar') or ''), 20, "the website's address")
        assert toolbar('title_bar') != SCREEN, "a restored website shows under the add-on's name"

    def run_over_a_private_page(self):
        self.open_user_page()
        private = f'{self.url.split("#")[0]}?private'
        open_incognito_tab(private)
        page = wait_for(lambda: next((t for t in targets() if t['url'] == private), None), 30,
                        'the private page')
        try:
            run(self.addon, BACKGROUND, 'await browser.runtime.openOptionsPage();')
            self.wait_screen()
            assert run(self.addon, 'options.html',
                       'return browser.extension.inIncognitoContext;') is False
            back()
            wait_for(lambda: not screen_shown(), 20, 'the screen to close')
            found = evaluate(page, 'document.visibilityState')
            assert found == 'visible', f'the private page: {found}'
        finally:
            browser = devtools()
            browser.call('Target.closeTarget', targetId=page['id'])
            browser.close()

    def run_remove_the_add_on(self):
        self.open_screen()
        run(self.addon, BACKGROUND, 'setTimeout(() => browser.management.uninstallSelf(), 100);')
        self.check_back_on_user_page()

    def run_from_the_settings_button(self):
        browser = devtools()
        target = browser.call('Target.createTarget', url='chrome://extensions')['targetId']
        try:
            page = wait_for(lambda: next((t for t in targets() if t['id'] == target), None), 30,
                            'chrome://extensions')
            wait_for(lambda: evaluate(page, '!!globalThis.chrome?.developerPrivate'), 30, 'its API')
            self.open_user_page()
            # What the button calls (chrome/browser/resources/extensions/service.ts).
            evaluate(page, f'chrome.developerPrivate.showOptions("{self.addon}")')
            self.wait_screen()
            back()
            self.check_back_on_user_page()
            # Turned off while its screen is open.
            self.open_screen()
            evaluate(page, f'chrome.management.setEnabled("{self.addon}", false)')
            try:
                self.check_back_on_user_page()
            finally:
                evaluate(page, f'chrome.management.setEnabled("{self.addon}", true)')
        finally:
            browser.call('Target.closeTarget', targetId=target)
            browser.close()

    def run_to_the_add_on(self):
        self.open_screen()
        page = run(self.addon, 'options.html', """
            const tab = await browser.tabs.getCurrent();
            return [tab.id, tab.active, window.answer, window.portMessage];""")
        assert page[1:] == [False, 'hello', 'connected'], page
        found = run(self.addon, BACKGROUND, """
            const ids = async query => (await browser.tabs.query(query)).map(tab => tab.id);
            return {sender: window.sender.tab.id, active: await ids({active: true}),
                    current: await ids({active: true, currentWindow: true}), all: await ids({}),
                    last: await ids({active: true, lastFocusedWindow: true}),
                    views: browser.extension.getViews({type: "tab"})
                                            .map(view => view.location.pathname),
                    activated: window.activated};""")
        assert page[0] in found.pop('all'), 'tabs.query({}) leaves the options page out'
        assert found == {'sender': page[0], 'active': [self.tab], 'current': [self.tab],
                         'last': [self.tab], 'views': ['/options.html'],
                         'activated': []}, (found, page, self.tab)
        # A Chrome extension's current window is the one in front, as Chromium has it.
        found = run(self.ids[CHROME], BACKGROUND, """
            const ids = query => new Promise(done =>
                chrome.tabs.query(query, tabs => done(tabs.map(tab => tab.id))));
            const last = await new Promise(done => chrome.windows.getLastFocused(done));
            return [await ids({active: true, currentWindow: true}),
                    await ids({active: true, lastFocusedWindow: true}),
                    await ids({active: true, windowId: last.id})];""")
        assert found == [[page[0]]] * 3, (found, page, self.tab)
        # As in Firefox, currentWindow is the page's own window in its query, and a call without a
        # tab ID is for the user's tab.
        found = run(self.addon, 'options.html', """
            const ids = async query => (await browser.tabs.query(query)).map(tab => tab.id);
            return [await ids({currentWindow: true}),
                    await ids({active: true, currentWindow: true}), await ids({active: true}),
                    (await browser.tabs.update({muted: false})).id];""")
        assert found == [[page[0]], [], [self.tab], self.tab], (found, page, self.tab)
        run(self.addon, 'options.html', 'setTimeout(() => window.close());')
        self.check_back_on_user_page()

    def run_links_and_tabs(self):
        self.open_screen()
        run(self.addon, 'options.html', 'document.querySelector("a").click();')
        wait_for(lambda: pages(self.addon, 'more.html'), 20, "the link's page")
        assert screen_shown(), 'the link left the screen'
        back()
        wait_for(lambda: not pages(self.addon, 'more.html'), 20, "the link's page to close")
        assert screen_shown() and pages(self.addon, 'options.html'), 'back left the screen'
        # The user sees a tab that the page opens, one from a link in it, or the background.
        link = 'document.querySelector("a").click();'
        for page, before in (('options.html', ''), ('more.html', link), (BACKGROUND, '')):
            self.open_screen()
            run(self.addon, 'options.html', before)
            new_tab = f'more.html?{time.monotonic_ns()}'
            run(self.addon, page, f'setTimeout(() => browser.tabs.create({{url: "{new_tab}"}}));')
            wait_for(lambda: not screen_shown(), 20, f'the screen to close for {page}')
            wait_for(lambda: not pages(self.addon, 'options.html'), 20, 'the options to close')
            active = run(self.addon, BACKGROUND, """
                const [tab] = await browser.tabs.query({active: true});
                return tab.url || tab.pendingUrl;""")
            assert active.endswith(new_tab), f'from {page}: {active}'

    def run_keyboard_picker_and_rotation(self):
        self.open_screen()
        time.sleep(2)  # its first paint
        height = run(self.addon, 'options.html', 'return visualViewport.height;')
        tap_page(0.3)
        wait_for(lambda: run(self.addon, 'options.html', 'return visualViewport.height;')
                 < height * 0.8, 20, 'the keyboard to make the page smaller')
        shell('input text typed')
        wait_for(lambda: run(self.addon, 'options.html', 'return text.value;') == 'typed', 20,
                 'the typed text')
        back()  # closes the keyboard
        wait_for(lambda: run(self.addon, 'options.html', 'return visualViewport.height;')
                 > height * 0.9, 20, 'the keyboard to close')
        time.sleep(1)  # it still slides away, over the page
        tap_page(0.75)
        wait_for(lambda: PACKAGE not in front(), 20, 'the file picker')
        back()
        time.sleep(3)
        if PACKAGE not in front():  # a permission prompt came before the picker
            back()
        wait_for(screen_shown, 20, 'the screen after the file picker')
        # uiautomator, which the steps before ran, turns auto-rotate on again.
        shell('settings put system accelerometer_rotation 0; '
              'settings put system user_rotation 1')
        try:
            wait_for(lambda: run(self.addon, 'options.html', 'return innerWidth > innerHeight;'),
                     20, 'landscape')
            assert run(self.addon, 'options.html', 'return text.value;') == 'typed', 'reloaded'
        finally:
            shell('settings put system user_rotation 0')
        back()
        self.check_back_on_user_page()

    def run_controls(self):
        for name in (IN_TAB, CHROME):
            self.open_user_page()
            run(self.ids[name], BACKGROUND, """
                await new Promise(done => chrome.runtime.openOptionsPage(done));""")
            wait_for(lambda: pages(self.ids[name], 'options.html'), 30, f'{name}: the page')
            time.sleep(3)
            assert not screen_shown(), f'{name}: opened in the screen'
            active = run(self.ids[name], BACKGROUND, """
                const tabs = await new Promise(done => chrome.tabs.query({active: true}, done));
                return tabs.map(tab => new URL(tab.url).pathname);""")
            assert active == ['/options.html'], f'{name}: {active}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    saved = {name: shell(f'settings get {name}').strip()
             for name in ('system accelerometer_rotation', 'system user_rotation',
                          'secure show_ime_with_hard_keyboard')}
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ids = write_extensions(tmp)
        (tmp / 'site').mkdir()
        (tmp / 'site/index.html').write_text('<!DOCTYPE html><title>Website</title>A website')
        port = serve(tmp / 'site').server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        slow_server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), OnceHandler)
        slow_server.daemon_threads = True
        threading.Thread(target=slow_server.serve_forever, daemon=True).start()
        slow = slow_server.server_address[1]
        adb('reverse', f'tcp:{slow}', f'tcp:{slow}')
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        for number in range(len(ids)):
            adb('push', str(tmp / f'options{number}'), f'{EXTENSIONS}/options{number}')
        folders = ','.join(f'{EXTENSIONS}/options{number}' for number in range(len(ids)))
        (tmp / 'command-line').write_text(f'_ --load-extension={folders}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            # Unpacked extensions run in developer mode only.
            restart()
            shell('settings put system accelerometer_rotation 0; '
                  'settings put system user_rotation 0; '
                  'settings put secure show_ime_with_hard_keyboard 1')
            test = Test(ids, f'http://127.0.0.1:{port}/index.html', f'http://127.0.0.1:{slow}')
            for name, step in (('runtime.openOptionsPage and back', test.run_from_the_api),
                               ('the settings button, and the add-on turned off',
                                test.run_from_the_settings_button),
                               ('the page to the add-on', test.run_to_the_add_on),
                               ('links and new tabs', test.run_links_and_tabs),
                               ("a website's and another extension's page",
                                test.run_foreign_pages),
                               ('a website that Android restores', test.run_restored_website),
                               ('over a private page', test.run_over_a_private_page),
                               ('keyboard, file picker and rotation',
                                test.run_keyboard_picker_and_rotation),
                               ('open_in_tab and a Chrome extension', test.run_controls),
                               ('the add-on removed', test.run_remove_the_add_on)):
                try:
                    step()
                    print(f'pass: {name}', flush=True)
                except AssertionError as error:
                    failures.append(name)
                    print(f'FAIL: {name}: {error}', flush=True)
        finally:
            for name, value in saved.items():
                shell(f'settings put {name} {0 if value == "null" else value}')
            while screen_shown():
                back()
                time.sleep(2)
            developer_mode(was_developer_mode)
            adb('reverse', '--remove', f'tcp:{port}')
            adb('reverse', '--remove', f'tcp:{slow}')
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'am force-stop {PACKAGE}')
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
