#!/usr/bin/env python3
"""End-to-end test of what extensions do on Android as on desktop
(zakius/tennessine#71), on the emulator or a rooted device, with the browser
installed there.

Four test extensions load with --load-extension: a split mode one
("incognito": "split") and one with chrome_url_overrides' new tab page and
chrome_settings_overrides' search engine and home page. A local HTTPS server,
which --host-resolver-rules maps example.org to, serves the search engine and
the home page. Two Firefox add-ons test script registration in Manifest V2 and V3. The test, with developer mode on, which unpacked extensions
need:
- finds SharedArrayBuffer in the split mode extension's background page;
- long-presses a link and taps the one item that a Chrome extension and a
  Firefox add-on each have in its menu, which must reach them;
- searches from the address bar, which must reach the extension's search
  engine, and taps Home, which must open its home page;
- opens a new tab, which shows the extension's new tab page, keeps the page
  at Chromium's "Did you mean to change this page?" if it asks, and restarts
  the browser: the restored tab shows it again, not an error;
- lets the split mode extension into incognito, opens an incognito tab after
  the restart, and finds its incognito background page next to its own;
  then closes and opens incognito tabs a few times (the incognito profile
  goes and comes back each time, crbug.com/40274462), with the browser
  running throughout.
It puts developer mode back, removes the command line and the extensions at
the end. With APK, it first installs that build over the installed one (an
x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/extensions_test.py [APK]
"""
import argparse
import base64
import hashlib
import http.server
import json
import re
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from screenshots import PACKAGE, Devtools, adb, devtools, shell, tap
from xpi_install_test import shows_text, tap_text, targets, wait_for

HOST = 'example.org'
# In the addresses that the browser keeps in its cache: a tab restored without
# the test's command line loads them from the real example.org, and no run
# may get an earlier run's page from the cache.
RUN = secrets.token_hex(4)
HOME_PATH = f'/extension-home-{RUN}'
HOME = f'https://{HOST}{HOME_PATH}'
SEARCH = f'https://{HOST}/extension-search'
QUERY = f'tennessinetestquery{RUN}'
# The browser reads it on a userdebug build (AndroidInfo.isDebugAndroid()).
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
EXTENSIONS = '/data/local/tmp/extensions-test'
PREFERENCES = f'/data/data/{PACKAGE}/app_chrome/Default/Preferences'
INCOGNITO_ROUNDS = 3
# The menu items of the split mode extension and of the Manifest V2 add-on.
CHROME_ITEM = 'Chrome menu item'
FIREFOX_ITEM = 'Firefox menu item'
LINK_PATH = f'/link-{RUN}'


def openssl(*args, data=None):
    return subprocess.run(['openssl', *args], input=data, check=True,
                          capture_output=True).stdout


def extension_key(folder, name):
    """A manifest key, so the extension's ID is known; returns the key and the ID
    (crx_file::id_util: the first 16 bytes of its SHA-256, in a to p)."""
    key = folder / f'{name}.pem'
    openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048', '-out', key)
    public_key = openssl('pkey', '-in', key, '-pubout', '-outform', 'DER')
    digest = hashlib.sha256(public_key).hexdigest()[:32]
    return (base64.b64encode(public_key).decode(),
            digest.translate(str.maketrans('0123456789abcdef', 'abcdefghijklmnop')))


def write_extension(folder, files):
    folder.mkdir()
    for name, text in files.items():
        (folder / name).write_text(text)


def menu_item(api, title):
    """A background script with one item in a link's menu, which saves its clicks' links."""
    return f"""window.clicks = [];
{api}.create({{id: 'item', title: '{title}', contexts: ['link']}});
{api}.onClicked.addListener(info => clicks.push(info.linkUrl));
"""


def extensions(folder):
    """The test extensions in FOLDER; returns their IDs: split mode's and the
    overriding one's."""
    split_key, split_id = extension_key(folder, 'split')
    write_extension(folder / 'split', {
        'manifest.json': json.dumps({
            'manifest_version': 2, 'name': 'Split mode test', 'version': '1.0', 'key': split_key,
            'incognito': 'split', 'background': {'scripts': ['background.js']},
            'permissions': ['contextMenus'],
        }),
        'background.js': 'window.incognito = chrome.extension.inIncognitoContext;\n'
                         + menu_item('chrome.contextMenus', CHROME_ITEM),
    })
    overrides_key, overrides_id = extension_key(folder, 'overrides')
    write_extension(folder / 'overrides', {
        'manifest.json': json.dumps({
            'manifest_version': 3, 'name': 'Overrides test', 'version': '1.0',
            'key': overrides_key,
            'chrome_url_overrides': {'newtab': 'newtab.html'},
            'chrome_settings_overrides': {
                'homepage': HOME,
                'search_provider': {
                    'name': 'Extension search', 'keyword': 'extensionsearch',
                    'search_url': f'{SEARCH}?q={{searchTerms}}',
                    'favicon_url': f'https://{HOST}/favicon.ico',
                    'encoding': 'UTF-8', 'is_default': True,
                },
            },
        }),
        'newtab.html': '<!doctype html><title>Extension new tab</title><p>Extension new tab',
    })
    scripts = []
    for version in (2, 3):
        name = f'scripts{version}'
        key, addon_id = extension_key(folder, name)
        manifest = {
            'manifest_version': version, 'name': name, 'version': '1.0', 'key': key,
            'browser_specific_settings': {'gecko': {'id': f'{name}@example.org'}},
            'permissions': ['scripting'],
        }
        if version == 2:
            manifest['user_scripts'] = {}
            manifest['permissions'].append('menus')
            manifest['background'] = {'scripts': ['background.js']}
        else:
            manifest['optional_permissions'] = ['userScripts']
        files = {
            'manifest.json': json.dumps(manifest),
            'page.html': '<!doctype html><title>Script registration</title>',
            'probe.js': 'document.documentElement.dataset.injected = "yes";',
        }
        if version == 2:
            files['background.js'] = menu_item('browser.menus', FIREFOX_ITEM)
        write_extension(folder / name, files)
        scripts.append(addon_id)
    return split_id, overrides_id, scripts


class Server(http.server.ThreadingHTTPServer):
    paths = []  # the paths asked for, in order

    def handle_error(self, request, client_address):
        pass  # a connection that the browser opened and closed unused


class Handler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        self.request.do_handshake()  # in this connection's own thread
        super().setup()

    def do_GET(self):
        self.server.paths.append(self.path)
        body = b'<!doctype html><meta name="viewport" content="width=device-width">test page'
        if self.path == LINK_PATH:
            body += b'<a href="/linked" style="position:fixed;inset:0">link</a>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve(folder):
    """The HTTPS server, with a self-signed certificate; returns it and the
    certificate's SPKI hash, which --ignore-certificate-errors-spki-list takes."""
    openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
            '-keyout', folder / 'tls-key.pem', '-out', folder / 'tls.pem',
            '-subj', f'/CN={HOST}', '-addext', f'subjectAltName=DNS:{HOST}')
    public_key = openssl('x509', '-in', folder / 'tls.pem', '-pubkey', '-noout')
    der = openssl('pkey', '-pubin', '-outform', 'der', data=public_key)
    server = Server(('127.0.0.1', 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / 'tls.pem', folder / 'tls-key.pem')
    server.socket = context.wrap_socket(server.socket, server_side=True,
                                        do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, base64.b64encode(hashlib.sha256(der).digest()).decode()


def pid():
    return shell(f'pidof {PACKAGE} || true').strip()


def start():
    """Starts the browser from the launcher and waits for DevTools."""
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    wait_for(lambda: any(t['type'] == 'page' for t in targets()), 60, 'a tab')
    time.sleep(3)  # restoring the tabs


def restart():
    # Home first: the app saves its tabs as it goes to the background.
    shell('input keyevent KEYCODE_HOME')
    time.sleep(2)
    shell(f'am force-stop {PACKAGE}')
    start()


def evaluate(target, expression):
    """EXPRESSION's value in TARGET, awaited, as JSON."""
    session = Devtools(target['webSocketDebuggerUrl'])
    try:
        result = session.call('Runtime.evaluate', expression=expression, awaitPromise=True,
                              returnByValue=True)
    finally:
        session.close()
    if 'exceptionDetails' in result:
        raise AssertionError(f'{expression}: {result["exceptionDetails"]}')
    return result['result'].get('value')


def backgrounds(extension_id):
    """The extension's background pages; DevTools on Android lists them as
    "other", not "background_page"."""
    prefix = f'chrome-extension://{extension_id}/'
    return [t for t in targets() if t['url'].startswith(prefix)]


def extensions_page(expression):
    """Evaluates EXPRESSION on chrome://extensions, opened for it, then closes it."""
    browser = devtools()
    target_id = browser.call('Target.createTarget', url='chrome://extensions')['targetId']
    page = wait_for(lambda: next((t for t in targets() if t['id'] == target_id), None),
                    30, 'chrome://extensions')
    # EXPRESSION needs the API, which only the loaded page has.
    wait_for(lambda: evaluate(page, 'document.readyState === "complete" && '
                                    '!!globalThis.chrome?.developerPrivate'), 30,
             'chrome://extensions to load')
    result = evaluate(page, expression)
    browser.call('Target.closeTarget', targetId=target_id)
    browser.close()
    return result


def developer_mode(on):
    """Sets developer mode; returns what it was."""
    return extensions_page(
        'new Promise(done => chrome.developerPrivate.getProfileConfiguration(config =>'
        f' chrome.developerPrivate.updateProfileConfiguration({{inDeveloperMode: {json.dumps(on)}}},'
        ' () => done(config.inDeveloperMode))))')


def saved_settings(extension_id):
    """What the browser has saved about the extension in its Preferences file."""
    settings = json.loads(shell(f'cat {PREFERENCES}'))['extensions']['settings']
    return settings.get(extension_id, {})


def run_shared_array_buffer(split_id):
    target = wait_for(lambda: next(iter(backgrounds(split_id)), None), 30,
                      'the split mode extension')
    found = evaluate(target, 'typeof SharedArrayBuffer')
    assert found == 'function', f'typeof SharedArrayBuffer in its background page: {found}'


def run_registration(addons):
    """Firefox's registration checks on Android (dubna#479 and #480)."""
    extensions_page(
        "chrome.developerPrivate.updateExtensionConfiguration("
        f"{{extensionId: '{addons[1]}', userScriptsAccess: true}})")
    browser = devtools()
    for addon in addons:
        url = f'chrome-extension://{addon}/page.html'
        tab = browser.call('Target.createTarget', url=url)['targetId']
        try:
            page = wait_for(lambda: next((t for t in targets() if t['id'] == tab and
                                          t['url'] == url), None), 30, url)
            wait_for(lambda: evaluate(page, 'document.title') == 'Script registration', 30, url)
            session = Devtools(page['webSocketDebuggerUrl'])
            try:
                result = session.call('Runtime.evaluate', userGesture=True, awaitPromise=True,
                                      returnByValue=True, expression=r"""
                  (async () => {
                    const mv3 = browser.runtime.getManifest().manifest_version === 3;
                    if (mv3 && !await browser.permissions.request({permissions: ['userScripts']}))
                      return "permission refused";
                    const matches = ["moz-extension://*/*"];
                    const own = browser.runtime.getURL("probe.js");
                    const bad = {matches, js: [{file: "probe.js"}]};
                    const registrations = mv3
                      ? [() => browser.userScripts.register([{...bad, id: "user"}])]
                      : [() => browser.userScripts.register(bad),
                         () => browser.contentScripts.register(bad)];
                    for (const register of registrations) {
                      try { register(); return "accepted extension pattern"; }
                      catch (e) { if (!e.message.includes("matches.0")) return e.message; }
                    }
                    const script = {matches, id: "inert", runAt: "document_end",
                                    persistAcrossSessions: false};
                    try {
                      browser.scripting.registerContentScripts([{...script, js: [own]}]);
                      return "accepted absolute file";
                    } catch (e) {
                      if (!e.message.includes("must be a relative URL")) return e.message;
                    }
                    await browser.scripting.registerContentScripts([{...script, js: ["probe.js"]}]);
                    const [saved] = await browser.scripting.getRegisteredContentScripts();
                    return saved.matches;
                  })()""")
                assert result['result'].get('value') == ['moz-extension://*/*'], result
                session.call('Page.navigate', url=url + '?check')
                wait_for(lambda: evaluate(page, 'location.search === "?check" && '
                                          'document.readyState === "complete"'), 30, url)
                assert evaluate(page, 'document.title === "Script registration" && '
                                '!document.documentElement.dataset.injected'), url
            finally:
                session.close()
        finally:
            browser.call('Target.closeTarget', targetId=tab)
    browser.close()


def run_menu_items(split_id, addon_id):
    """An extension with one item in a page's menu has it at the top level."""
    url = f'https://{HOST}{LINK_PATH}'
    shell(f"am start -a android.intent.action.VIEW -d '{url}' {PACKAGE}")
    page = wait_for(lambda: next((t for t in targets() if t['url'] == url), None), 30, url)
    wait_for(lambda: evaluate(page, 'document.readyState') == 'complete', 30, url)
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
    middle = f'{width // 2} {height // 2}'
    for extension_id, title in ((split_id, CHROME_ITEM), (addon_id, FIREFOX_ITEM)):
        background = wait_for(lambda: next(iter(backgrounds(extension_id)), None), 30, title)

        def tap_item():
            if tap_text(title):
                return True
            if shows_text('Copy link address'):
                # The item is below the visible part of the open menu.
                shell(f'input swipe {width // 2} {height // 2} {width // 2} {height // 4} 300')
            else:
                shell(f'input swipe {middle} {middle} 1000')
            return False

        wait_for(tap_item, 30, title)
        wait_for(lambda: not shows_text(title), 10, f'the menu to close after {title}')
        wait_for(lambda: evaluate(background, 'clicks'), 10, f'the click on {title}', slow_start=0)
        clicks = evaluate(background, 'clicks')
        assert clicks == [f'https://{HOST}/linked'], f'{title}: {clicks}'
    browser = devtools()
    browser.call('Target.closeTarget', targetId=page['id'])
    browser.close()


def run_search(server):
    wait_for(lambda: tap(resource_id='url_bar'), 30, 'the address bar')
    time.sleep(1)
    shell(f"input text '{QUERY}'")
    shell('input keyevent KEYCODE_ENTER')
    wait_for(lambda: f'/extension-search?q={QUERY}' in server.paths, 30,
             "the extension's search engine")


def run_home(server):
    wait_for(lambda: tap(resource_id='home_button'), 30, 'Home')
    wait_for(lambda: HOME_PATH in server.paths, 30, "the extension's home page")


def new_tab_page(overrides_id):
    """The tab that shows the extension's new tab page. DevTools lists it by the
    address bar's chrome://newtab/, so the page's own location tells."""
    url = f'chrome-extension://{overrides_id}/newtab.html'
    for target in targets():
        if target['type'] == 'page' and target['url'] in ('chrome://newtab/', url):
            if evaluate(target, 'location.href') == url:
                return target
    return None


def keep_new_tab_page():
    """Answers Chromium's "Did you mean to change this page?" with "Keep it" when
    it shows, which depends on what the profile has seen before."""
    deadline = time.time() + 5
    while time.time() < deadline:
        if tap_text('Keep it'):
            return
        time.sleep(1)


def run_new_tab_page(overrides_id):
    browser = devtools()
    browser.call('Target.createTarget', url='chrome://newtab/')
    browser.close()
    target = wait_for(lambda: new_tab_page(overrides_id), 30, "the extension's new tab page")
    wait_for(lambda: evaluate(target, 'document.title') == 'Extension new tab', 30,
             'it to load')
    keep_new_tab_page()
    restart()
    target = wait_for(lambda: new_tab_page(overrides_id), 30, 'the restored new tab page')
    wait_for(lambda: evaluate(target, 'document.title') == 'Extension new tab', 30,
             'the restored new tab page to load')
    keep_new_tab_page()
    # Otherwise each run leaves one more tab for every later start to restore.
    browser = devtools()
    browser.call('Target.closeTarget', targetId=target['id'])
    browser.close()


def incognito_pages():
    return [t for t in targets() if t['type'] == 'page' and t['url'].startswith(f'https://{HOST}/incognito')]


def open_incognito_tab(number):
    """Opens an incognito tab from the app menu, then a page in it."""
    def tap_menu_item():
        # The menu also closes by itself when the GPU process restarts, as the emulator's does
        # now and then: then it opens again.
        if tap_text('New Incognito tab'):
            return True
        tap(resource_id='menu_button')
        return False

    wait_for(tap_menu_item, 30, 'New Incognito tab')
    wait_for(lambda: tap(resource_id='url_bar'), 30, 'the address bar')
    time.sleep(1)
    shell(f"input text 'https://{HOST}/incognito{number}'")
    shell('input keyevent KEYCODE_ENTER')
    wait_for(incognito_pages, 30, 'the incognito page')


def close_tabs_beside(background):
    """Closes every tab in the browser context of BACKGROUND, an incognito
    background page, so that the incognito profile goes, whatever page a tab
    shows."""
    browser = devtools()
    infos = browser.call('Target.getTargets')['targetInfos']
    context = next(i['browserContextId'] for i in infos if i['targetId'] == background['id'])
    for info in infos:
        if info['type'] == 'page' and info['browserContextId'] == context:
            browser.call('Target.closeTarget', targetId=info['targetId'])
    browser.close()


def run_incognito(split_id):
    browser_pid = pid()
    for number in range(1, INCOGNITO_ROUNDS + 1):
        open_incognito_tab(number)
        pages = wait_for(lambda: len(backgrounds(split_id)) == 2 and backgrounds(split_id), 30,
                         f'its incognito background page in round {number}')
        contexts = {page['id']: evaluate(page, 'window.incognito') for page in pages}
        assert sorted(contexts.values()) == [False, True], \
            f'inIncognitoContext of its pages: {sorted(contexts.values())}'
        close_tabs_beside(next(page for page in pages if contexts[page['id']]))
        wait_for(lambda: len(backgrounds(split_id)) == 1, 30,
                 f'its incognito background page to close in round {number}')
        assert pid() == browser_pid, f'the browser restarted in incognito round {number}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    failures = []

    def run(name, step, *step_args):
        try:
            step(*step_args)
            print(f'pass: {name}')
        except AssertionError as error:
            failures.append(name)
            print(f'FAIL: {name}: {error}')

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        split_id, overrides_id, scripts = extensions(tmp)
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        for name in ('split', 'overrides', 'scripts2', 'scripts3'):
            adb('push', str(tmp / name), f'{EXTENSIONS}/{name}')
        server, spki = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        (tmp / 'command-line').write_text(
            f'_ --host-resolver-rules="MAP {HOST} 127.0.0.1:{port}"'
            f' --ignore-certificate-errors-spki-list={spki}'
            f' --load-extension={EXTENSIONS}/split,{EXTENSIONS}/overrides,'
            f'{EXTENSIONS}/scripts2,{EXTENSIONS}/scripts3\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            # Unpacked extensions run in developer mode only.
            restart()
            run('SharedArrayBuffer', run_shared_array_buffer, split_id)
            run('Firefox script registration', run_registration, scripts)
            run('menu items', run_menu_items, split_id, scripts[0])
            run('search engine', run_search, server)
            run('home page', run_home, server)
            # Split mode in incognito, which the next restart starts with.
            extensions_page(
                f"chrome.developerPrivate.updateExtensionConfiguration("
                f"{{extensionId: '{split_id}', incognitoAccess: true}})")
            # The browser saves it about 10 s later, and a restart before that
            # loses it.
            wait_for(lambda: saved_settings(split_id).get('incognito'), 30, 'its incognito access to be saved')
            run('new tab page', run_new_tab_page, overrides_id)
            run('incognito', run_incognito, split_id)
            # Its home page would stay in force for the next test, also without its files.
            extensions_page(f"chrome.management.setEnabled('{overrides_id}', false)")
            wait_for(lambda: saved_settings(overrides_id).get('disable_reasons'), 30,
                     'the overriding extension to be saved as disabled')
        finally:
            developer_mode(was_developer_mode)
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'am force-stop {PACKAGE}')
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
