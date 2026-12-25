#!/usr/bin/env python3
"""End-to-end test of extensions from outside the Chrome Web Store on Android
(zakius/tennessine#71), on the emulator or a rooted device, with the browser
installed there.

A local HTTPS server, which --host-resolver-rules maps Opera's and Edge's
add-on store hosts and a host under example.com to, serves test .crx files signed by their
developer's key alone, as those stores' are (src/chrome/browser/
off_store_installs). The test installs one from Opera's store: its page shows
"Add to Opera" only to a desktop Opera's User-Agent header, and its download
redirects to Opera's CDN. Then one from Edge's package URL, linked from
example.com, which redirects to Edge's CDN over plain http: a local HTTP
server stands in for it under a new host each run, so HTTPS-First mode warns
first, as it does the first time on the real one, and the test continues to
the site. Then one from Edge's store's Get button, which opens the package
URL: the stand-in for its page turns the button on only in Edge with
chrome.webstorePrivate, as the real one does, and shows it only to a desktop
browser. Its download from the CDN, now allowed, gets the warning about a file
over plain http, which the test keeps. Then one that an installer extension, loaded with
--load-extension, downloads from example.com. Each time it accepts the
install prompt, waits for the extension's background page and uninstalls it.
Edge's downloads, which no tap started again, first get Chromium's warning
that the file might be harmful, and the test keeps it; the extension's skips
the warning, which Android has no tab to show for it.
Then the extension downloads another while a test app's half-transparent
overlay covers the screen (overlay_app.py), and the install prompt must take
the tap through it. First, under the same overlay, Chromium's location
permission dialog, which drops taps under another app's window, must ignore
one, which shows that the overlay covers the browser.
Last, a .crx that a page on example.com links to, which mustn't install: it
gets the warning for a file that might be harmful, and kept anyway, no prompt
shows. It removes the command line and the run's downloads at the end. With APK, it first
installs that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/off_store_install_test.py [APK]
"""
import argparse
import base64
import hashlib
import http.server
import io
import json
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import overlay_app
from screenshots import PACKAGE, Devtools, adb, shell
from xpi_install_test import (background, shows_text, tap_link, tap_text, uninstall, wait_for,
                              wait_uninstalled)

OPERA = 'addons.opera.com'
OPERA_CDN = 'addons-extensions.operacdn.com'
EDGE = 'edge.microsoft.com'
EDGE_STORE = 'microsoftedge.microsoft.com'
# This run's file names: a name that the browser downloaded before brings up
# "Download file again?". Edge's CDN goes under a host of its own, which
# HTTPS-First mode hasn't been told to allow yet.
RUN = secrets.token_hex(4)
# The other site, under a host new each run too: Chromium doesn't warn about a .crx
# that a tap downloads from a site visited before today.
OTHER = f'other-{RUN}.example.com'
EDGE_CDN = f'msedgeextensions.t{RUN}.tlu.dl.delivery.mp.microsoft.com'
EDGE_PACKAGE = f'http://{EDGE_CDN}/filestreamingservice/files/edge-{RUN}'
# The Get button's download, from the CDN host that HTTPS-First mode allowed
# for the package URL: a download over plain http that an https page starts.
EDGE_GET_PACKAGE = f'http://{EDGE_CDN}/filestreamingservice/files/edge-get-{RUN}'
OPERA_PACKAGE = f'https://{OPERA_CDN}/media/direct/opera-{RUN}.crx'
INSTALLED_CRX = f'https://{OTHER}/installed-{RUN}.crx'
OVERLAY_CRX = f'https://{OTHER}/overlay-{RUN}.crx'
LOCATION_PAGE = f'https://{OTHER}/location.html'
DOWNLOADS = '/sdcard/Download'
HOSTS = (OPERA, OPERA_CDN, EDGE, EDGE_STORE, OTHER)
OPERA_PAGE = f'https://{OPERA}/en/extensions/details/test/'
EDGE_STORE_PAGE = f'https://{EDGE_STORE}/addons/detail/test/'
EDGE_LINK = f'https://{OTHER}/edge.html'
OTHER_LINK = f'https://{OTHER}/other.html'
# The browser reads it on a userdebug build (AndroidInfo.isDebugAndroid()).
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
INSTALLER = '/data/local/tmp/off-store-installer'
CRX_TYPE = 'application/x-chrome-extension'


def openssl(*args, data=None):
    return subprocess.run(['openssl', *args], input=data, check=True,
                          capture_output=True).stdout


def new_key(folder, name):
    """An RSA key in FOLDER; returns its path and its public key (DER SPKI)."""
    key = folder / f'{name}.pem'
    openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048', '-out', key)
    return key, openssl('pkey', '-in', key, '-pubout', '-outform', 'DER')


def extension_id(public_key):
    """crx_file::id_util: the first 16 bytes of the key's SHA-256, in a to p."""
    digest = hashlib.sha256(public_key).hexdigest()[:32]
    return digest.translate(str.maketrans('0123456789abcdef', 'abcdefghijklmnop'))


def proto_field(number, data):
    """A protobuf length-delimited field."""
    def varint(n):
        out = b''
        while n > 0x7f:
            out += bytes([n & 0x7f | 0x80])
            n >>= 7
        return out + bytes([n])
    return varint(number << 3 | 2) + varint(len(data)) + data


def crx(key, public_key, name):
    """A CRX3 of a test extension NAME, signed by KEY alone (crx3.proto): no
    Chrome Web Store signature."""
    manifest = {
        'manifest_version': 2,
        'name': name,
        'version': '1.0',
        'background': {'scripts': ['background.js']},
    }
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as zip_file:
        zip_file.writestr('manifest.json', json.dumps(manifest))
        zip_file.writestr('background.js', 'window.started = true;\n')
    archive = archive.getvalue()
    crx_id = hashlib.sha256(public_key).digest()[:16]
    signed_data = proto_field(1, crx_id)
    signature = openssl('dgst', '-sha256', '-sign', key,
                        data=b'CRX3 SignedData\x00' + len(signed_data).to_bytes(4, 'little')
                        + signed_data + archive)
    # sha256_with_rsa (2): AsymmetricKeyProof; signed_header_data (10000).
    header = (proto_field(2, proto_field(1, public_key) + proto_field(2, signature))
              + proto_field(10000, signed_data))
    return b'Cr24' + (3).to_bytes(4, 'little') + len(header).to_bytes(4, 'little') + header + archive


def edge_package_url(addon_id):
    """Edge's package URL for ADDON_ID, as its store's Get button opens it."""
    return (f'https://{EDGE}/extensionwebstorebase/v1/crx?response=redirect'
            f'&x=id%3D{addon_id}%26installsource%3Dondemand%26uc')


def edge_store_page(addon_id):
    """A stand-in for Edge's store's page of ADDON_ID: like the real one, it
    turns its Get button on only in Edge, from navigator.userAgentData, with
    chrome.webstorePrivate, and installs through that. The button fills the
    page."""
    return f'''<!doctype html><meta name="viewport" content="width=device-width">
<button id="get" disabled style="position:fixed;inset:0">Get</button>
<script>
const edge = navigator.userAgentData.brands.some(b => b.brand.includes('Microsoft Edge'));
const api = typeof chrome == 'object' && chrome.webstorePrivate;
get.disabled = !(edge && api);
get.onclick = () => api.isInIncognitoMode(() => api.beginInstallWithManifest3(
    {{id: '{addon_id}', manifest: '{{}}', iconUrl: '', localizedName: 'Test',
     isMicrosoftStore: true}},
    result => {{ if (result === '') api.completeInstall('{addon_id}', () => {{}}); }}));
</script>'''


def link_page(target):
    # The link fills the page, so the middle of the screen is on it.
    return ('<!doctype html><meta name="viewport" content="width=device-width">'
            f'<a href="{target}" style="position:fixed;inset:0">{target}</a>')


class Server(http.server.ThreadingHTTPServer):
    crx_files = None  # a .crx's URL: its bytes; main() gives both servers one
    opera_user_agents = []  # the User-Agent headers of Opera's store, in order
    edge_store_user_agents = []  # and of Edge's
    edge_get_id = None  # the extension that Edge's store's page offers

    def handle_error(self, request, client_address):
        pass  # a connection that the browser opened and closed unused


class Handler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        if isinstance(self.request, ssl.SSLSocket):
            self.request.do_handshake()  # in this connection's own thread
        super().setup()

    def reply(self, status, content_type=None, body=b'', location=None):
        self.send_response(status)
        if location:
            self.send_header('Location', location)
        if content_type:
            self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        host = self.headers['Host'].split(':')[0]
        scheme = 'https' if isinstance(self.request, ssl.SSLSocket) else 'http'
        url = f'{scheme}://{host}{self.path}'
        user_agent = self.headers['User-Agent'] or ''
        # What Opera's store takes for a desktop Opera.
        desktop_opera = ' OPR/' in user_agent and 'Mobile' not in user_agent
        if host == OPERA:
            self.server.opera_user_agents.append(user_agent)
        if host == EDGE_STORE:
            self.server.edge_store_user_agents.append(user_agent)
        if url == OPERA_PAGE:
            page = link_page('/extensions/download/test/') if desktop_opera else 'Get Opera'
            self.reply(200, 'text/html', page.encode())
        elif url == f'https://{OPERA}/extensions/download/test/' and desktop_opera:
            self.reply(302, location=OPERA_PACKAGE)
        elif url == EDGE_LINK:
            self.reply(200, 'text/html',
                       link_page(f'https://{EDGE}/extensionwebstorebase/v1/crx?x=test').encode())
        elif url == f'https://{EDGE}/extensionwebstorebase/v1/crx?x=test':
            self.reply(302, location=EDGE_PACKAGE)
        elif url == EDGE_STORE_PAGE:
            # The real store sends a phone to a page about Edge for Android.
            page = (edge_store_page(self.server.edge_get_id) if 'Mobile' not in user_agent
                    else 'Get Microsoft Edge')
            self.reply(200, 'text/html', page.encode())
        elif url == edge_package_url(self.server.edge_get_id):
            self.reply(302, location=EDGE_GET_PACKAGE)
        elif url == LOCATION_PAGE:
            page = '<script>navigator.geolocation.getCurrentPosition(() => {})</script>'
            self.reply(200, 'text/html', page.encode())
        elif url == OTHER_LINK:
            self.reply(200, 'text/html', link_page(f'/other-{RUN}.crx').encode())
        elif url in self.server.crx_files:
            self.reply(200, CRX_TYPE, self.server.crx_files[url])
        else:
            self.reply(404)

    def log_message(self, *args):
        pass


def certificate(folder):
    """A self-signed certificate for HOSTS; returns its SPKI hash, which
    --ignore-certificate-errors-spki-list takes."""
    names = ','.join(f'DNS:{host}' for host in HOSTS)
    openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
            '-keyout', folder / 'tls-key.pem', '-out', folder / 'tls.pem',
            '-subj', f'/CN={OTHER}', '-addext', f'subjectAltName={names}')
    public_key = openssl('x509', '-in', folder / 'tls.pem', '-pubkey', '-noout')
    der = openssl('pkey', '-pubin', '-outform', 'der', data=public_key)
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def serve(folder=None):
    """The HTTPS server, with FOLDER's certificate, or without FOLDER the HTTP
    one."""
    server = Server(('127.0.0.1', 0), Handler)
    if folder:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / 'tls.pem', folder / 'tls-key.pem')
        # Handler.setup() does each handshake, so that a slow client doesn't
        # hold up the others.
        server.socket = context.wrap_socket(server.socket, server_side=True,
                                            do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def installer_extension(folder, public_key):
    """The installer extension's folder: it downloads .crx files when asked."""
    folder.mkdir()
    (folder / 'manifest.json').write_text(json.dumps({
        'manifest_version': 2,
        'name': 'Off-store installer test',
        'version': '1.0',
        'key': base64.b64encode(public_key).decode(),
        'permissions': ['downloads'],
        'background': {'scripts': ['background.js']},
    }))
    (folder / 'background.js').write_text('')
    return folder


def expect_install(addon_id):
    """Accepts the install prompt, waits for the extension's background page,
    then uninstalls it."""
    wait_for(lambda: tap_text(r'Add extension'), 60, 'the install prompt')
    target = wait_for(lambda: background(addon_id), 30, 'the extension to start')
    session = Devtools(target['webSocketDebuggerUrl'])
    wait_for(lambda: session.call('Runtime.evaluate',
                                  expression='window.started === true')['result']['value'],
             30, 'its background script')
    session.close()
    wait_for(lambda: tap_text(r'Got it'), 30, 'the post-install dialog')
    uninstall(addon_id)


def run_opera(server, addon_id):
    tap_link(OPERA_PAGE)
    page_agent = server.opera_user_agents[0] if server.opera_user_agents else ''
    assert ' OPR/' in page_agent, f"Opera's store got {page_agent!r}"
    expect_install(addon_id)


def keep_anyway():
    """Keeps a .crx that Chromium warns might be harmful: one whose download no
    tap started gets the warning, wherever it comes from."""
    wait_for(lambda: tap_text(r'Download anyway'), 60, "the warning about the .crx")


def run_edge(addon_id):
    tap_link(EDGE_LINK)
    # HTTPS-First mode's warning about the CDN's plain http. Its "Continue to
    # site" starts the download again, without the tap.
    wait_for(lambda: tap_text(r'Continue to site'), 60, "HTTPS-First mode's warning")
    keep_anyway()
    expect_install(addon_id)


def run_edge_store(server, addon_id):
    tap_link(EDGE_STORE_PAGE)
    page_agent = server.edge_store_user_agents[0] if server.edge_store_user_agents else ''
    assert 'Mobile' not in page_agent, f"Edge's store got {page_agent!r}"
    # The package URL's run had HTTPS-First mode allow the CDN, so this is
    # Chromium's warning about a file over plain http that an https page's
    # download gets (extensions-edge-package-warning.patch).
    wait_for(lambda: tap_text(r'Keep'), 60, 'the warning about a file over plain http')
    # Perhaps the warning that the file might be harmful too.
    wait_for(lambda: shows_text('Add extension') or (tap_text(r'Download anyway') and False),
             60, 'the install prompt')
    expect_install(addon_id)


def run_installer(installer_id, addon_id, crx_url=INSTALLED_CRX):
    target = wait_for(lambda: background(installer_id), 30, 'the installer extension')
    session = Devtools(target['webSocketDebuggerUrl'])
    session.call('Runtime.evaluate',
                 expression=f"chrome.downloads.download({{url: '{crx_url}'}})")
    session.close()
    expect_install(addon_id)


def run_overlay(folder, installer_id, addon_id):
    """The install prompt takes a tap under another app's overlay, the test app
    that it builds in FOLDER."""
    try:
        overlay_app.install(folder)
    except Exception as error:
        raise AssertionError(f'the overlay app did not install: {error}') from error
    overlay_app.show()
    try:
        shell(f'am start -a android.intent.action.VIEW -d {LOCATION_PAGE} {PACKAGE}')
        wait_for(lambda: shows_text('Never allow'), 60, 'the location permission dialog')
        time.sleep(3)  # past the dialog's tap protection
        assert tap_text(r'Never allow'), 'no Never allow to tap'
        time.sleep(3)
        assert shows_text('Never allow'), \
            'the permission dialog took a tap under the overlay, so the overlay covers nothing'
        shell('input keyevent KEYCODE_BACK')
        run_installer(installer_id, addon_id, OVERLAY_CRX)
    finally:
        overlay_app.hide()


def run_other(addon_id):
    """A .crx from another site gets Chromium's warning for a file that might be
    harmful, and kept anyway, doesn't install."""
    tap_link(OTHER_LINK)
    keep_anyway()
    time.sleep(15)  # the download, and the prompt it would bring
    assert not shows_text('Add extension'), f'an install prompt for a .crx from {OTHER}'
    assert not background(addon_id), f'the .crx from {OTHER} installed'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        spki = certificate(tmp)
        ids = {}
        server = serve(tmp)
        http_server = serve()
        server.crx_files = http_server.crx_files = {}
        for name, url in (('opera', OPERA_PACKAGE),
                          ('edge', EDGE_PACKAGE),
                          ('edge_get', EDGE_GET_PACKAGE),
                          ('installed', INSTALLED_CRX),
                          ('overlay', OVERLAY_CRX),
                          ('other', f'https://{OTHER}/other-{RUN}.crx')):
            key, public_key = new_key(tmp, name)
            ids[name] = extension_id(public_key)
            server.crx_files[url] = crx(key, public_key, f'Off-store test {name}')
        server.edge_get_id = ids['edge_get']
        _, installer_key = new_key(tmp, 'installer')
        installer_id = extension_id(installer_key)
        shell(f'rm -rf {INSTALLER}')  # adb push puts a folder inside one that's there
        adb('push', str(installer_extension(tmp / 'installer', installer_key)), INSTALLER)
        port = server.server_address[1]
        http_port = http_server.server_address[1]
        for forwarded in (port, http_port):
            adb('reverse', f'tcp:{forwarded}', f'tcp:{forwarded}')
        rules = ','.join([f'MAP {host} 127.0.0.1:{port}' for host in HOSTS]
                         + [f'MAP {EDGE_CDN} 127.0.0.1:{http_port}'])
        (tmp / 'command-line').write_text(f'_ --host-resolver-rules="{rules}"'
                                          f' --ignore-certificate-errors-spki-list={spki}'
                                          f' --load-extension={INSTALLER}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {INSTALLER}')
        # Its next start reads the command line.
        shell(f'am force-stop {PACKAGE}')
        failures = 0
        runs = (("Opera's store", lambda: run_opera(server, ids['opera'])),
                ("Edge's package URL", lambda: run_edge(ids['edge'])),
                ("Edge's store's Get button", lambda: run_edge_store(server, ids['edge_get'])),
                ('an extension', lambda: run_installer(installer_id, ids['installed'])),
                ("the prompt under another app's overlay",
                 lambda: run_overlay(tmp / 'overlay-app', installer_id, ids['overlay'])),
                ('another site', lambda: run_other(ids['other'])))
        try:
            for name, run in runs:
                try:
                    run()
                    print(f'pass: {name}')
                except AssertionError as error:
                    failures += 1
                    print(f'FAIL: {name}: {error}')
                    shell('input keyevent KEYCODE_BACK')  # a dialog that it left
            if not failures:  # a failed run leaves its extension
                wait_uninstalled(*ids.values())
        finally:
            shell(f'rm -rf {COMMAND_LINE} {INSTALLER} {DOWNLOADS}/*{RUN}*')
            overlay_app.uninstall()
            shell(f'am force-stop {PACKAGE}')
            for forwarded in (port, http_port):
                adb('reverse', '--remove', f'tcp:{forwarded}')
            server.shutdown()
            http_server.shutdown()
    print(f'{len(runs) - failures} of {len(runs)} passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
