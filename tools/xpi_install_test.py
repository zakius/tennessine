#!/usr/bin/env python3
"""End-to-end test of a downloaded .xpi on Android (zakius/tennessine#47), on
the emulator or an attached device, with the browser installed there.

A local server, reached through `adb reverse`, serves a page whose link to a
test .xpi fills the screen. The test taps it, accepts the install prompt, and
checks that its background sees moz-extension: addresses, that the page loads
its public file at one, an interactive sign-in from the background and the ID
its Gecko ID gives (dubna's firefox_gecko_id.cc), then uninstalls it. Its icons
are an SVG, as uBlock Origin's and Pouch's are, which a packed install doesn't
decode (zakius/dubna#37). The first run downloads the .xpi
to a free name; each later one over the file of the run before, where
Android asks whether to overwrite it. Each checks that its download took a
new name. Then a .xpi whose manifest has no name, which can't install: the
test finds the message that says why (zakius/dubna#206), and so for a .xpi
without a Gecko ID. Then one that may collect technical data if the user lets
it: the prompt's checkbox is on at first, and the add-on starts with the answer
(zakius/tennessine#164). Then the first .xpi in an incognito tab, where it
installs for the normal profile and its file goes (zakius/dubna#558). Then
an unsigned .xpi, which installs once the test accepts the prompt, whose
warning says that Mozilla hasn't checked it (zakius/dubna#233); the test
uninstalls it. Each .xpi but the unsigned one
and the one without a Gecko ID is signed as AMO signs one (zakius/dubna#219),
by a test root that the browser trusts with
--firefox-add-ons-signature-root in its command line, which a userdebug
build, as the emulator's, reads; the test removes it at the end.
addons.mozilla.org doesn't know these add-ons, so each manifest with a Gecko ID
has the gecko_android key; xpi_android_listing_test.py tests that rule. With
APK, it first installs that build over the installed one (an x86_64 build for
the emulator: ./tennessine.py build x64).

Usage: tools/xpi_install_test.py [--repeat N] [APK]
  N: the runs, 2 by default, so that one meets a file of the .xpi's name
"""
import argparse
import base64
import functools
import hashlib
import html
import http.server
import io
import json
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from screenshots import DATA, DEVTOOLS_PORT, PACKAGE, Devtools, adb, devtools, shell, tap

GECKO_ID = 'xpi-install-test@tennessine.test'
NAME = 'XPI install test'
# The manifest error of an add-on without a name (manifest_constants.h).
BROKEN_ERROR = "Required value 'name' is missing or invalid."
# What firefox_xpi_installer.cc says, as Firefox, of a .xpi without a Gecko
# ID or a signature: it has no ID.
NO_GECKO_ID_ERROR = 'This add-on could not be installed because it appears to be corrupt.'
# The unsigned .xpi's Gecko ID, and its install prompt's warning (dubna's
# oganesson_firefox_add_ons_strings.grdp).
UNSIGNED_GECKO_ID = 'xpi-unsigned-test@tennessine.test'
UNSIGNED_WARNING = "Mozilla hasn't checked this add-on."
# The .xpi with an optional data collection permission, and its checkbox.
DATA_GECKO_ID = 'xpi-data-test@tennessine.test'
TECHNICAL_DATA = 'Share technical and interaction data with extension developer'
DOWNLOADS = '/sdcard/Download'
# The browser reads its command line there on a userdebug build
# (AndroidInfo.isDebugAndroid()), and the test root for the switch next to it.
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
DEVICE_ROOT = '/data/local/tmp/xpi-install-test-root.pem'


def extension_id(gecko_id):
    """crx_file::id_util::GenerateId(): the SHA-256's first 16 bytes in a to p."""
    digest = hashlib.sha256(gecko_id.encode()).hexdigest()[:32]
    return digest.translate(str.maketrans('0123456789abcdef', 'abcdefghijklmnop'))


def openssl(folder, *args):
    subprocess.run(['openssl', *args], cwd=folder, check=True, capture_output=True)


def signing_root(folder):
    """A test root for AMO signatures in FOLDER: root.pem and root.key."""
    openssl(folder, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=signing-root.tennessine.test', '-keyout', 'root.key',
            '-out', 'root.pem')
    return Path(folder, 'root.pem')


def amo_signed(files, signer_id, root):
    """FILES ({path: text}) with AMO's signature added in META-INF/, as
    Firefox checks it: manifest.mf gives each file's SHA-256, mozilla.sf
    manifest.mf's, and mozilla.rsa is a PKCS #7 of mozilla.sf by a code
    signing certificate whose common name is SIGNER_ID, from ROOT."""
    def digest(text):
        return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()

    manifest = 'Manifest-Version: 1.0\n\n' + ''.join(
        f'Name: {name}\nSHA256-Digest: {digest(text)}\n\n' for name, text in files.items())
    sf = f'Signature-Version: 1.0\nSHA256-Digest-Manifest: {digest(manifest)}\n\n'
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, 'mozilla.sf').write_text(sf)
        Path(folder, 'add-on.ext').write_text(
            'keyUsage = critical, digitalSignature\nextendedKeyUsage = codeSigning\n')
        openssl(folder, 'req', '-newkey', 'rsa:2048', '-nodes', '-subj', f'/CN={signer_id}',
                '-keyout', 'add-on.key', '-out', 'add-on.csr')
        openssl(folder, 'x509', '-req', '-in', 'add-on.csr', '-CA', str(root),
                '-CAkey', str(root.with_name('root.key')), '-set_serial', '1', '-days', '1',
                '-extfile', 'add-on.ext', '-out', 'add-on.pem')
        openssl(folder, 'cms', '-sign', '-binary', '-in', 'mozilla.sf', '-signer', 'add-on.pem',
                '-inkey', 'add-on.key', '-md', 'sha256', '-nosmimecap', '-outform', 'DER',
                '-out', 'mozilla.rsa')
        rsa = Path(folder, 'mozilla.rsa').read_bytes()
    return {**files, 'META-INF/manifest.mf': manifest, 'META-INF/mozilla.sf': sf,
            'META-INF/mozilla.rsa': rsa}


def xpi(root, broken=False, gecko_id=GECKO_ID, signed=True, gecko_android=True, version='1.0',
        permissions=(), optional_data=()):
    """A test .xpi, signed by ROOT for its Gecko ID unless not SIGNED;
    without a Gecko ID, unsigned. Its manifest has Firefox for Android's key
    unless not GECKO_ANDROID. OPTIONAL_DATA is the data it may collect if the
    user lets it."""
    manifest = {
        'manifest_version': 2,
        'name': NAME,
        'version': version,
        'permissions': list(permissions),
        'browser_specific_settings': {'gecko': {'id': gecko_id}},
        'background': {'scripts': ['background.js']},
        'icons': {'48': 'icon.svg', '96': 'icon.svg'},
        'browser_action': {'default_icon': {'48': 'icon.svg'}},
        'web_accessible_resources': ['icon.svg'],
    }
    if gecko_android:
        manifest['browser_specific_settings']['gecko_android'] = {}
    if optional_data:
        manifest['browser_specific_settings']['gecko']['data_collection_permissions'] = {
            'required': ['none'], 'optional': list(optional_data)}
    if broken:
        del manifest['name']
    if not gecko_id:
        del manifest['browser_specific_settings']
    files = {
        'manifest.json': json.dumps(manifest),
        'background.js': 'window.started = true;\n'
                         'window.granted = browser.permissions.getAll();\n',
        'icon.svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
                    '<rect width="16" height="16" fill="green"/></svg>',
    }
    if gecko_id and signed:
        files = amo_signed(files, gecko_id, root)
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(directory):
    handler = functools.partial(QuietHandler, directory=directory)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def targets():
    adb('forward', f'tcp:{DEVTOOLS_PORT}', 'localabstract:chrome_devtools_remote')
    url = f'http://127.0.0.1:{DEVTOOLS_PORT}/json/list'
    try:
        return json.loads(urllib.request.urlopen(url, timeout=10).read())
    except OSError:
        return []


# What a start of the browser can add to any wait on the emulator. Its GPU process now and then
# hangs, and no page shows until Chromium's GPU watchdog ends that process: 15 s on Android, twice
# that after the browser came to the foreground, plus another 15 s. With hardening_test's switches
# on, a page's request can also leave the browser about 14 s late after a start (zakius/dubna#356).
SLOW_START = 45


def wait_for(check, timeout, what, slow_start=SLOW_START):
    """CHECK()'s first true result, within TIMEOUT seconds and SLOW_START more. A wait that
    needed some of SLOW_START says so in the log: if many do, the browser got slower. A check
    expected to stay false passes slow_start=0, as it waits all of it."""
    start = time.time()
    while time.time() < start + timeout + slow_start:
        result = check()
        if result:
            if time.time() > start + timeout:
                print(f'  slow {time.time() - start:.0f} s, over {timeout} s, for {what}', flush=True)
            return result
        time.sleep(1)
    raise AssertionError(f'timed out after {timeout + slow_start}s waiting for {what}')


def wait_loaded(session, url):
    """Waits until the tab of SESSION has loaded URL. targets() lists a URL as soon as its
    navigation starts, while the tab still holds the document before it (about:blank in a new
    tab), which is complete too."""
    def loaded():
        try:
            result = session.call('Runtime.evaluate', returnByValue=True,
                                  expression='[location.href, document.readyState]')
        except SystemExit:  # Devtools.call's exit on an error: a document that went away
            return False
        return result['result'].get('value') == [url, 'complete']
    wait_for(loaded, 30, f'{url} to load')


def background(addon_id):
    prefix = f'chrome-extension://{addon_id}/'
    return next((t for t in targets() if t['url'].startswith(prefix)), None)


def uninstall(addon_id):
    """Uninstalls the add-on from its background page, without a prompt."""
    target = background(addon_id)
    if not target:
        return
    session = Devtools(target['webSocketDebuggerUrl'])
    # Once DevTools has answered: the page closes with the add-on.
    session.call('Runtime.evaluate',
                 expression='setTimeout(() => chrome.management.uninstallSelf(), 100)')
    session.close()
    wait_for(lambda: not background(addon_id), 30, 'the add-on to go')


def wait_uninstalled(*addon_ids):
    """Waits until the profile on disk has none of the add-ons. The browser saves its
    preferences up to 10 s late: one that a test stops before has the add-on again at its next
    start, with what else changed since, such as a container's rules."""
    def saved():
        text = shell(f"cat '{PREFERENCES}' 2>/dev/null || true")
        if not text.strip():
            return True  # no profile yet
        installed = json.loads(text).get('extensions', {}).get('settings', {})
        return not any(addon_id in installed for addon_id in addon_ids)
    wait_for(saved, 30, 'the profile without the add-on')


def screen():
    """The views on screen, as uiautomator's XML. It gets killed under a high load: try again."""
    for left in reversed(range(5)):
        try:
            shell('uiautomator dump /sdcard/ui.xml')
            return shell('cat /sdcard/ui.xml')
        except subprocess.CalledProcessError:
            if not left:
                raise
            time.sleep(1)


def tap_text(pattern):
    """Taps the view whose text matches PATTERN; False if none shows."""
    for node in re.finditer(r'<node [^>]*>', screen()):
        text = re.search(r' text="([^"]*)"', node.group())
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node.group())
        if text and bounds and re.fullmatch(pattern, text.group(1)):
            x1, y1, x2, y2 = map(int, bounds.groups())
            shell(f'input tap {(x1 + x2) // 2} {(y1 + y2) // 2}')
            return True
    return False


def shows_text(text):
    """Whether a view on screen has TEXT in its text."""
    # The dump escapes quotes: ' is &apos;. A text with " in it is in single quotes.
    return any(text in html.unescape(found)
               for found in re.findall(r""" text=("[^"]*"|'[^']*')""", screen()))


def close_installed_dialog():
    """Closes the dialog that follows an install. While one waits, even on a tab in the
    background, Android shows no message, such as an install error."""
    def closed():
        # On a busy machine a tap can miss the button, as the dialog still moves in.
        tap_text('Got it')
        time.sleep(2)  # its way out, when another tap would hit the page below
        return not shows_text('Got it')
    wait_for(lambda: shows_text('Got it'), 30, 'the post-install dialog')
    wait_for(closed, 30, 'the post-install dialog to close')


def downloaded():
    # A taken name gets a number: "test (1).xpi".
    return {name for name in shell(f'ls -1 {DOWNLOADS}').splitlines()
            if name.startswith('test') and name.endswith('.xpi')}


def open_tab(url):
    shell(f"am start -a android.intent.action.VIEW -d '{url}' {PACKAGE}")


def open_incognito_tab(url):
    """Opens an incognito tab from the app menu, then URL in it."""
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
    shell(f"input text '{url}'")
    shell('input keyevent KEYCODE_ENTER')


def tap_link(url, open_page=open_tab):
    """Opens the page at URL in a new tab, with OPEN_PAGE, and taps its link, which fills the
    page. Returns the tab."""
    # An earlier tab, or one restored from the last run, may have the URL. The server doesn't
    # get the fragment.
    url = f'{url}#{time.monotonic_ns()}'
    open_page(url)
    target = wait_for(lambda: next((t for t in targets()
                                    if t['type'] == 'page' and t['url'] == url), None),
                      30, 'the test page')
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_loaded(session, url)
    session.close()
    time.sleep(2)  # its first paint
    # The link fills the page, so the middle of the screen is on it.
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
    shell(f'input tap {width // 2} {height // 2}')
    return target


def write_page(folder, link):
    """The page for tap_link() to the .xpi named LINK, beside it in FOLDER."""
    Path(folder, link).with_suffix('.html').write_text(
        '<!doctype html><meta name="viewport" content="width=device-width">'
        f'<a href="{link}" style="position:fixed;inset:0">Install {link}</a>')


def clear_downloads(names):
    """Deletes the downloads whose names start with one of NAMES. Through
    MediaStore, which keeps its row of a file removed beside it: a later
    download given that name then can't be published there, so the browser
    can't open it, and no prompt comes."""
    where = ' OR '.join(f"_display_name LIKE '{name}%.xpi'" for name in names)
    shell(f'content delete --uri content://media/external/downloads --where "{where}"')
    shell('rm -f ' + ' '.join(f'{DOWNLOADS}/{name}*.xpi' for name in names))


def run_broken(url, error):
    """A .xpi that can't install says why in a message on the tab. It may wait
    behind the download's own message."""
    tap_link(url)
    wait_for(lambda: shows_text(error), 60, 'the install error')


def cancel_sign_in(session, url):
    session.call('Runtime.evaluate', expression=f"""
        window.outcome = browser.identity.launchWebAuthFlow({{
            interactive: true, url: {json.dumps(url)}
        }}).catch(error => error.message);
        void 0;
    """)
    tab = wait_for(lambda: next((t for t in targets() if t['url'] == url), None),
                   30, 'the sign-in window')
    popup = Devtools(tab['webSocketDebuggerUrl'])
    wait_loaded(popup, url)
    popup.call('Page.close')
    popup.close()
    result = session.call('Runtime.evaluate', awaitPromise=True, expression='window.outcome')
    assert result['result'].get('value') == 'User cancelled or denied access.', result


def check_files_from_a_page(url, addon_id):
    """The tab at URL, a web page, loads the add-on's public file at its
    moz-extension: address, and not the private one."""
    page = next(t for t in targets() if t['type'] == 'page' and t['url'].startswith(url))
    session = Devtools(page['webSocketDebuggerUrl'])
    loaded = session.call('Runtime.evaluate', awaitPromise=True, returnByValue=True, expression=f'''
        Promise.all(['icon.svg', 'background.js'].map(file =>
            fetch('moz-extension://{addon_id}/' + file).then(answer => answer.ok, () => false)))''')
    session.close()
    assert loaded['result'].get('value') == [True, False], loaded


def open_file_in_a_tab(addon_id):
    """A new tab opens the add-on's public file at its moz-extension: address."""
    browser = devtools()
    target_id = browser.call('Target.createTarget',
                             url=f'moz-extension://{addon_id}/icon.svg')['targetId']
    tab = wait_for(lambda: next((t for t in targets() if t['id'] == target_id), None),
                   30, 'the tab with the public file')
    session = Devtools(tab['webSocketDebuggerUrl'])
    # The file is the add-on's own document, which sees that address too.
    wait_loaded(session, f'moz-extension://{addon_id}/icon.svg')
    shown = session.call('Runtime.evaluate', returnByValue=True,
                         expression='document.documentElement.localName')
    assert shown['result'].get('value') == 'svg', shown
    session.close()
    browser.call('Target.closeTarget', targetId=target_id)
    browser.close()


def run_once(port, addon_id, again):
    uninstall(addon_id)
    before = downloaded()
    assert bool(before) == again, f'earlier downloads: {sorted(before)}'
    tap_link(f'http://localhost:{port}/test.html')
    wait_for(lambda: tap_text(r'Add extension'), 30, 'the install prompt')
    target = wait_for(lambda: background(addon_id), 30, 'the add-on to start')
    # The page is listed before its script runs.
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_for(lambda: session.call('Runtime.evaluate',
                                  expression='window.started === true')['result']['value'],
             30, 'its background script')
    # As in Firefox (zakius/dubna#460).
    addresses = session.call('Runtime.evaluate', returnByValue=True, expression='''
        [location.protocol, browser.runtime.getURL('')]''')['result'].get('value')
    assert addresses == ['moz-extension:', f'moz-extension://{addon_id}/'], addresses
    close_installed_dialog()
    check_files_from_a_page(f'http://localhost:{port}/test.html', addon_id)
    open_file_in_a_tab(addon_id)
    # The provider waits for its window to be visible. An immediate 302
    # would finish before WebAuthFlow hands the WebContents to Android.
    expected = 'https://' + hashlib.sha1(GECKO_ID.encode()).hexdigest() + '.extensions.allizom.org/cb'
    if not again:
        cancel_sign_in(session, f'http://localhost:{port}/cancel.html')
    url = f'http://localhost:{port}/login.html'
    result = session.call('Runtime.evaluate', awaitPromise=True, returnByValue=True,
                          expression=f"""(async () => {{
        const callback = browser.identity.getRedirectURL("cb");
        if (callback !== {json.dumps(expected)}) return callback;
        return browser.identity.launchWebAuthFlow({{
            interactive: true, url: {json.dumps(url)} + "?redirect_uri=" + encodeURIComponent(callback)
        }});
    }})()""")
    session.close()
    assert result['result'].get('value') == expected + '?code=accepted', result
    new = downloaded() - before
    assert len(new) == 1, f'new downloads: {sorted(new)}'
    uninstall(addon_id)


def run_incognito(url, addon_id):
    """A .xpi tapped in an incognito tab installs for the normal profile, without access to
    incognito tabs, and its file goes (zakius/dubna#558)."""
    uninstall(addon_id)
    before = downloaded()
    tab = tap_link(url, open_incognito_tab)
    wait_for(lambda: tap_text(r'Add extension'), 30, 'the install prompt')
    target = wait_for(lambda: background(addon_id), 30, 'the add-on to start')
    session = Devtools(target['webSocketDebuggerUrl'])
    allowed = session.call('Runtime.evaluate', awaitPromise=True, returnByValue=True, expression="""
        browser.extension.isAllowedIncognitoAccess().then(
            allowed => [allowed, browser.extension.inIncognitoContext])""")
    session.close()
    assert allowed['result'].get('value') == [False, False], allowed
    wait_for(lambda: downloaded() == before, 10, 'the .xpi to go')
    close_installed_dialog()
    browser = devtools()
    browser.call('Target.closeTarget', targetId=tab['id'])
    browser.close()
    uninstall(addon_id)


def run_unsigned(url, addon_id):
    """An unsigned .xpi installs once the prompt, with its warning, is
    accepted."""
    uninstall(addon_id)
    tap_link(url)
    wait_for(lambda: shows_text(UNSIGNED_WARNING), 30, 'the warning in the install prompt')
    # Its permissions have no text, so there is no list with a heading (zakius/dubna#576).
    assert not shows_text('It can:'), 'a heading above no permissions'
    wait_for(lambda: tap_text(r'Add extension'), 30, 'the install prompt')
    target = wait_for(lambda: background(addon_id), 30, 'the add-on to start')
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_for(lambda: session.call('Runtime.evaluate',
                                  expression='window.started === true')['result']['value'],
             30, 'its background script')
    result = session.call('Runtime.evaluate', awaitPromise=True, expression=f"""
        browser.identity.launchWebAuthFlow({{url: {json.dumps(url)}}}).catch(error => error.message)
    """)
    assert 'signed' in result['result'].get('value', ''), result
    session.close()
    close_installed_dialog()
    uninstall(addon_id)


def technical_data_checked():
    """Whether the install prompt's checkbox is on; None without one."""
    for node in re.findall(r'<node [^>]*>', screen()):
        if f' text="{TECHNICAL_DATA}"' in node:
            return ' checked="true"' in node
    return None


def run_technical_data(url, addon_id, allow):
    """The prompt's checkbox starts on, and the add-on has the answer as it starts."""
    uninstall(addon_id)
    tap_link(url)
    wait_for(lambda: technical_data_checked() is not None, 30, 'the checkbox')
    assert technical_data_checked(), 'the checkbox is off at first'
    if not allow:
        time.sleep(1)  # the prompt ignores taps for a moment after it opens
        wait_for(lambda: tap_text(TECHNICAL_DATA) and not technical_data_checked(), 30,
                 'the checkbox to go off')
    wait_for(lambda: tap_text(r'Add extension'), 30, 'the install prompt')
    target = wait_for(lambda: background(addon_id), 30, 'the add-on to start')
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_for(lambda: session.call('Runtime.evaluate',
                                  expression='window.started === true')['result']['value'],
             30, 'its background script')
    granted = session.call('Runtime.evaluate', awaitPromise=True, returnByValue=True,
                           expression='window.granted.then(all => all.data_collection)')
    session.close()
    assert granted['result'].get('value') == (['technicalAndInteraction'] if allow else []), granted
    close_installed_dialog()
    uninstall(addon_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    parser.add_argument('--repeat', type=int, default=2)
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    # The root's key in a folder of its own, which the server doesn't serve.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as keys:
        root = signing_root(keys)
        Path(tmp, 'test.xpi').write_bytes(xpi(root, permissions=['identity']))
        Path(tmp, 'login.html').write_text('''<!doctype html><title>Sign in</title><script>
            function answer() {
              if (document.visibilityState === "visible")
                location.href = new URL(location).searchParams.get("redirect_uri") + "?code=accepted";
            }
            document.addEventListener("visibilitychange", answer);
            onload = () => requestAnimationFrame(answer);
        </script>''')
        Path(tmp, 'cancel.html').write_text('<!doctype html><title>Cancel sign-in</title>')
        # Not test*.xpi, which downloaded() counts.
        Path(tmp, 'broken.xpi').write_bytes(xpi(root, broken=True))
        Path(tmp, 'no-id.xpi').write_bytes(xpi(root, gecko_id=None))
        Path(tmp, 'unsigned.xpi').write_bytes(
            xpi(root, gecko_id=UNSIGNED_GECKO_ID, signed=False, permissions=['identity']))
        Path(tmp, 'data.xpi').write_bytes(
            xpi(root, gecko_id=DATA_GECKO_ID, optional_data=['technicalAndInteraction']))
        names = ('test', 'broken', 'no-id', 'unsigned', 'data')
        for name in names:
            write_page(tmp, f'{name}.xpi')
        server = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        # Record even a speculative connection that sends no HTTP bytes.
        connections = []

        class Callback(socketserver.BaseRequestHandler):
            def handle(self):
                connections.append(self.client_address)

        sink = socketserver.TCPServer(('127.0.0.1', 0), Callback)
        threading.Thread(target=sink.serve_forever, daemon=True).start()
        callback_port = f'tcp:{sink.server_address[1]}'
        adb('reverse', callback_port, callback_port)
        adb('push', str(root), DEVICE_ROOT)
        Path(keys, 'command-line').write_text(
            f'_ --firefox-add-ons-signature-root={DEVICE_ROOT} '
            f'--host-resolver-rules="MAP *.allizom.org 127.0.0.1:{sink.server_address[1]}"\n')
        adb('push', str(Path(keys, 'command-line')), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE} {DEVICE_ROOT}')
        # Its next start reads the command line.
        shell(f'am force-stop {PACKAGE}')
        addon_id = extension_id(GECKO_ID)
        # Once: each later run downloads the .xpi again, over a file of its
        # name, which takes a new one.
        clear_downloads(names)
        failures = 0
        try:
            for run in range(1, args.repeat + 1):
                try:
                    run_once(port, addon_id, again=run > 1)
                    print(f'{run}/{args.repeat} pass')
                except AssertionError as error:
                    failures += 1
                    print(f'{run}/{args.repeat} FAIL: {error}')
            for name, page, text in (('broken', 'broken.html', BROKEN_ERROR),
                                     ('no Gecko ID', 'no-id.html', NO_GECKO_ID_ERROR)):
                try:
                    run_broken(f'http://localhost:{port}/{page}', text)
                    print(f'{name} .xpi pass')
                except AssertionError as error:
                    failures += 1
                    print(f'{name} .xpi FAIL: {error}')
            try:
                run_incognito(f'http://localhost:{port}/test.html', addon_id)
                print('incognito .xpi pass')
            except AssertionError as error:
                failures += 1
                print(f'incognito .xpi FAIL: {error}')
            try:
                run_unsigned(f'http://localhost:{port}/unsigned.html',
                             extension_id(UNSIGNED_GECKO_ID))
                print('unsigned .xpi pass')
            except AssertionError as error:
                failures += 1
                print(f'unsigned .xpi FAIL: {error}')
            for allow in (True, False):
                name = f'technical data {"allowed" if allow else "refused"}'
                try:
                    run_technical_data(f'http://localhost:{port}/data.html',
                                       extension_id(DATA_GECKO_ID), allow)
                    print(f'{name} pass')
                except AssertionError as error:
                    failures += 1
                    print(f'{name} FAIL: {error}')
            if not failures:  # a failed run leaves its add-on
                wait_uninstalled(addon_id, extension_id(UNSIGNED_GECKO_ID),
                                 extension_id(DATA_GECKO_ID))
        finally:
            shell(f'rm -f {COMMAND_LINE} {DEVICE_ROOT}')
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
            adb('reverse', '--remove', callback_port)
            sink.shutdown()
            sink.server_close()
        assert not connections, f'Connections to the callback host: {connections}'
    print(f'{args.repeat + 6 - failures} of {args.repeat + 6} passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
