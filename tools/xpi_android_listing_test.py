#!/usr/bin/env python3
"""End-to-end test of which Firefox add-ons install from a .xpi on Android
(zakius/tennessine#45), on the emulator or an attached device, with the
browser installed there.

The browser asks addons.mozilla.org (AMO) about the add-on's Gecko ID before
the install prompt, and installs only what AMO lists for Firefox for Android
(firefox_android_listing.cc). A local HTTPS server, which
--host-resolver-rules maps addons.mozilla.org to, stands in for AMO: its API
answers as AMO's does, and it serves the .xpi files and a page with a link to
each. The test taps the links. An add-on that AMO lists for Android installs
and one that it lists for desktop Firefox is refused, from AMO's own page and
from another site; one that AMO doesn't know, one that isn't public there,
and any while AMO doesn't answer install only if their manifest has
gecko_android; Multi-Account Containers installs though AMO lists it for
desktop Firefox. A refused one says why on the tab. The browser asks AMO
without a cookie or a referrer, and not about Multi-Account Containers. The
test removes the command line at the end. With APK, it first installs that build over the installed one (an
x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/xpi_android_listing_test.py [APK]
"""
import argparse
import json
import sys
import tempfile
import urllib.parse
from pathlib import Path

import amo_user_agent_test
import xpi_install_test
from amo_user_agent_test import AMO, COMMAND_LINE, certificate
from screenshots import PACKAGE, adb, shell
from xpi_install_test import (background, clear_downloads, extension_id, run_broken, run_unsigned,
                              wait_uninstalled, write_page, xpi)

API = '/api/v5/addons/addon/'
CONTAINERS = '@testpilot-containers'

# The reasons (dubna's oganesson_firefox_add_ons_strings.grdp).
DESKTOP_ONLY = "addons.mozilla.org doesn't list it for Firefox for Android."
UNKNOWN = "addons.mozilla.org doesn't know it"
UNREACHABLE = "addons.mozilla.org couldn't be asked"

DESKTOP = {'firefox': {'min': '128.0', 'max': '*'}}
ANDROID = {**DESKTOP, 'android': {'min': '128.0', 'max': '*'}}


def listed(compatibility):
    return 200, {'current_version': {'compatibility': compatibility}}


NOT_FOUND = 404, {'detail': 'Not found.'}
# Of an add-on that AMO signed for its developer to distribute, such as Zotero.
NOT_PUBLIC = 401, {'detail': 'Authentication credentials were not provided.',
                   'is_disabled_by_developer': False, 'is_disabled_by_mozilla': False}
NO_ANSWER = None  # the connection closes

# Each add-on: its .xpi's name, its Gecko ID, AMO's answer, whether its
# manifest has gecko_android, and why it is refused, or None if it installs.
# Refusals with the same reason aren't neighbours, so that the message of the
# one before can't pass for the next one's.
ADD_ONS = [
    ('listing-android', 'android@listing.test', listed(ANDROID), False, None),
    ('listing-desktop', 'desktop@listing.test', listed(DESKTOP), True, DESKTOP_ONLY),
    ('listing-containers', CONTAINERS, listed(DESKTOP), False, None),
    ('listing-unknown', 'unknown@listing.test', NOT_FOUND, False, UNKNOWN),
    ('listing-unknown-key', 'unknown-key@listing.test', NOT_FOUND, True, None),
    ('listing-offline', 'offline@listing.test', NO_ANSWER, False, UNREACHABLE),
    ('listing-offline-key', 'offline-key@listing.test', NO_ANSWER, True, None),
    ('listing-private', '{0f0e0d0c-0b0a-4908-8706-050403020100}', NOT_PUBLIC, False, UNKNOWN),
    ('listing-error', 'error@listing.test', (503, {}), False, UNREACHABLE),
]
ANSWERS = {gecko_id: answer for _, gecko_id, answer, _, _ in ADD_ONS}
# The ones that AMO's own page links to, as its "Add to Firefox" button does.
FROM_AMO = ('listing-android', 'listing-desktop')


class FakeAmo(amo_user_agent_test.Handler):
    folder = None  # of the pages and .xpi files
    requests = []  # the API requests: the Gecko ID and the headers

    def do_GET(self):
        if self.path.startswith(API):
            gecko_id = urllib.parse.unquote(self.path[len(API):].rstrip('/'))
            self.requests.append((gecko_id, self.headers))
            answer = ANSWERS.get(gecko_id, NOT_FOUND)
            if answer is NO_ANSWER:
                return
            status, body = answer
            self.send(status, 'application/json', json.dumps(body).encode())
            return
        file = Path(self.folder, Path(self.path).name)
        if not file.is_file():
            self.send(404, 'text/plain', b'')  # such as /favicon.ico
            return
        kind = 'text/html' if file.suffix == '.html' else 'application/x-xpinstall'
        self.send(200, kind, file.read_bytes())

    def send(self, status, content_type, data):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        # As a sign-in's: no later request to the API may bring it back.
        self.send_header('Set-Cookie', 'session=1; Path=/; Secure')
        if status == 401:
            # As AMO's: the browser mustn't ask the user to sign in.
            self.send_header('WWW-Authenticate', 'JWT realm="api"')
        self.end_headers()
        self.wfile.write(data)


def check(url, gecko_id, refusal):
    """Installs the .xpi that the page at URL links to, or finds REFUSAL."""
    addon_id = extension_id(gecko_id)
    FakeAmo.requests.clear()
    if refusal:
        run_broken(url, refusal)
        assert not background(addon_id), 'a refused add-on runs'
    else:
        run_unsigned(url, addon_id)
    asked = {asked_id for asked_id, _ in FakeAmo.requests}
    expected = set() if gecko_id == CONTAINERS else {gecko_id}
    assert asked == expected, f'the browser asked AMO about {asked}, not {expected}'
    for _, headers in FakeAmo.requests:
        for name in ('Cookie', 'Referer'):
            assert name not in headers, f'the request to AMO has {name}: {headers[name]}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    # The server's key in a folder of its own, which the servers don't serve.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as keys:
        for name, gecko_id, _, gecko_android, _ in ADD_ONS:
            Path(tmp, f'{name}.xpi').write_bytes(
                xpi(None, gecko_id=gecko_id, signed=False, gecko_android=gecko_android,
                    permissions=['identity']))  # for run_unsigned()'s sign-in check
            write_page(tmp, f'{name}.xpi')
        spki = certificate(Path(keys))
        FakeAmo.folder = tmp
        amo = amo_user_agent_test.serve(Path(keys), FakeAmo)
        site = xpi_install_test.serve(tmp)
        amo_port, site_port = amo.server_address[1], site.server_address[1]
        for port in (amo_port, site_port):
            adb('reverse', f'tcp:{port}', f'tcp:{port}')
        Path(keys, 'command-line').write_text(
            f'_ --host-resolver-rules="MAP {AMO} 127.0.0.1:{amo_port}"'
            f' --ignore-certificate-errors-spki-list={spki}\n')
        adb('push', str(Path(keys, 'command-line')), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}')
        # Its next start reads the command line.
        shell(f'am force-stop {PACKAGE}')
        clear_downloads(['listing-'])
        runs = [(f'https://{AMO}', name) for name in FROM_AMO]
        runs += [(f'http://localhost:{site_port}', name) for name, *_ in ADD_ONS]
        add_ons = {name: (gecko_id, refusal) for name, gecko_id, _, _, refusal in ADD_ONS}
        failures = 0
        try:
            for site_url, name in runs:
                try:
                    check(f'{site_url}/{name}.html', *add_ons[name])
                    print(f'{name}.xpi from {site_url} pass')
                except AssertionError as error:
                    failures += 1
                    print(f'{name}.xpi from {site_url} FAIL: {error}')
            if not failures:  # a failed run leaves its add-on
                wait_uninstalled(*(extension_id(gecko_id) for gecko_id, _ in add_ons.values()))
        finally:
            shell(f'rm -f {COMMAND_LINE}')
            for port, server in ((amo_port, amo), (site_port, site)):
                adb('reverse', '--remove', f'tcp:{port}')
                server.shutdown()
    print(f'{len(runs) - failures} of {len(runs)} passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
