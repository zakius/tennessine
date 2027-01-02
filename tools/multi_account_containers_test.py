#!/usr/bin/env python3
"""End-to-end test of Firefox's Multi-Account Containers add-on with
tennessine's containers (zakius/tennessine#46), on the emulator or an attached
device, with the browser installed there.

It downloads the add-on's current .xpi from addons.mozilla.org (AMO), so it
needs the network. A local HTTPS server, which --host-resolver-rules maps
addons.mozilla.org and example.com to, stands in for both: the add-on's page
there links to the .xpi only for desktop Firefox's user agent, as AMO's does.
The test installs the add-on from that page and opens its popup from the
extensions menu each time. The popup lists the browser's containers; one made
there shows in Settings > Containers and opens a new tab; Reopen this site in
opens the page in it, beside the page; Always open this site in adds a Traffic
Control rule, which Settings shows and which sends the site to the container,
as "Desktop site" there when that is on;
and the container deleted there is gone from Settings, with its tabs. The test
uninstalls the add-on, and removes its rule, its container and the command
line at the end. With APK, it first installs that build over the installed one
(an x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/multi_account_containers_test.py [APK]
"""
import argparse
import json
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import amo_user_agent_test
from amo_user_agent_test import (AMO, COMMAND_LINE, DESKTOP_UA, OTHER, SITES, certificate,
                                 set_desktop_site)
from extensions_test import evaluate
from screenshots import PACKAGE, SETTINGS, adb, shell, tap
from xpi_install_test import (clear_downloads, close_installed_dialog, extension_id, shows_text,
                              tap_link, tap_text, targets, uninstall, wait_for, wait_uninstalled)

GECKO_ID = '@testpilot-containers'
ADDON_ID = extension_id(GECKO_ID)
NAME = 'Firefox Multi-Account Containers'
DETAILS = f'https://{AMO}/api/v5/addons/addon/{GECKO_ID}/'
ADDON_PAGE = f'https://{AMO}/en-US/firefox/addon/multi-account-containers/'
XPI = 'multi_account_containers'
POPUP = f'chrome-extension://{ADDON_ID}/popup.html'
BACKGROUND = f'chrome-extension://{ADDON_ID}/js/background/index.html'
DESKTOP_FIREFOX = re.compile(
    r'Mozilla/5\.0 \(X11; Linux x86_64; rv:([\d.]+)\) Gecko/20100101 Firefox/\1')
CONTAINERS_SETTINGS = 'org.chromium.chrome.browser.containers.ContainersSettings'
CONTAINER = 'From the popup'
WORK = 'firefox-container-2'


class Sites(amo_user_agent_test.Handler):
    xpi = b''
    user_agents = {}  # of each path's requests

    def do_GET(self):
        if self.path.endswith('.xpi'):
            self.send('application/x-xpinstall', self.xpi)
            return
        self.user_agents.setdefault(self.path, []).append(self.headers['User-Agent'])
        body = '<!doctype html><meta name="viewport" content="width=device-width">'
        if self.headers['Host'] != AMO:
            body += f'<title>{self.path}</title>{self.path}'
        elif DESKTOP_FIREFOX.fullmatch(self.headers['User-Agent']):
            body += (f'<a href="/firefox/downloads/{XPI}.xpi"'
                     ' style="position:fixed;inset:0">Add to Firefox</a>')
        else:
            body += 'Not available for your browser'
        self.send('text/html', body.encode())

    def send(self, content_type, data):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def shown(url):
    """The add-on's page at URL, among those DevTools lists."""
    return next((t for t in targets() if t['url'].startswith(url)), None)


def in_background(expression):
    return evaluate(wait_for(lambda: shown(BACKGROUND), 30, 'the background page'), expression)


def tabs(query='{}'):
    """The browser's tabs, as the add-on sees them."""
    return in_background(f'browser.tabs.query({query})') or []


def in_popup(expression):
    target = shown(POPUP)
    return evaluate(target, expression) if target else None


def click(selector, text=None):
    """Clicks the popup's element SELECTOR, the one with TEXT if given, once it
    shows. The click comes after the answer, as it may close the popup."""
    find = (f'[...document.querySelectorAll({json.dumps(selector)})].find(e =>'
            f' e.checkVisibility() && ({json.dumps(text)} === null ||'
            f' e.textContent.trim() === {json.dumps(text)}))')
    wait_for(lambda: in_popup(
        f'(e => e ? (setTimeout(() => e.click(), 100), true) : false)({find})'),
        30, f'{text or selector} in the popup')
    time.sleep(1)


def open_popup():
    """Opens the add-on's popup from the extensions menu."""
    wait_for(lambda: tap(resource_id='extensions_menu_button'), 30, 'the extensions menu button')
    wait_for(lambda: tap_text(re.escape(NAME)), 30, "the add-on's row in the extensions menu")
    # Until its script lists the containers, popup.html has a placeholder row, "Default".
    wait_for(lambda: in_popup("!!document.querySelector("
                              "'#identities-list .menu-text:not([data-i18n-message-id])')"), 30,
             "the popup's containers")


def wait_popup_closed():
    wait_for(lambda: not shown(POPUP), 30, 'the popup to close')


def close_popup():
    """Closes the popup with Back, which first closes the keyboard if it shows."""
    while shown(POPUP):
        shell('input keyevent KEYCODE_BACK')
        time.sleep(2)


def listed():
    return in_popup("[...document.querySelectorAll('#identities-list .menu-text')]"
                    '.map(e => e.textContent)')


def open_page(path):
    """Opens a page of example.com in a new tab, as a link from another app;
    returns the tab once it shows, in whichever container that is."""
    url = f'https://{OTHER}{path}'
    shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')
    return shown_tab(url)


def shown_tab(url, store=None):
    """The active tab, once it has loaded URL, in the cookie store STORE."""
    def find():
        return next((t for t in tabs('{active: true, currentWindow: true}')
                     if t['url'] == url and t['status'] == 'complete'
                     and (store is None or t['cookieStoreId'] == store)), None)
    return wait_for(find, 30, f'{url} in {store or "a tab"}')


def in_settings(text):
    """Whether Settings > Containers shows TEXT, on any part of the page."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {CONTAINERS_SETTINGS}')
    wait_for(lambda: shows_text('Containers'), 30, 'Settings > Containers')
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
    found = shows_text(text)
    for _ in range(3):
        if found:
            break
        shell(f'input swipe {width // 2} {height * 3 // 4} {width // 2} {height // 4} 300')
        time.sleep(1)
        found = shows_text(text)
    shell('input keyevent KEYCODE_BACK')
    time.sleep(1)
    return found


def test_install():
    tap_link(ADDON_PAGE)
    wait_for(lambda: tap_text(r'Add extension'), 60, 'the install prompt')
    # siteAssociation.js is the last script of the background page.
    wait_for(lambda: in_background("typeof messageHandler === 'object' &&"
                                   ' !!window.siteAssociation && siteAssociation.supported'),
             30, "the background page's scripts")
    close_installed_dialog()
    # Past the popup's introduction.
    in_background("browser.storage.local.set({'onboarding-stage': 8})")


def test_new_container():
    open_page('/start')
    open_popup()
    names = listed()
    assert names == ['Personal', 'Work', 'Banking', 'Shopping'], f'the popup lists {names}'
    click('#manage-containers-link')
    click('#new-container')
    wait_for(lambda: in_popup(
        f"(e => e.checkVisibility() && (e.value = {json.dumps(CONTAINER)}, true))"
        "(document.querySelector('#edit-container-panel-name-input'))"), 30, 'the name field')
    click('#create-container-ok-link')
    wait_for(lambda: store_of(CONTAINER), 30, 'the new container')
    close_popup()
    assert in_settings(CONTAINER), 'Settings > Containers has no such container'


def store_of(name):
    return in_background(
        f'browser.contextualIdentities.query({{name: {json.dumps(name)}}})'
        '.then(found => found[0]?.cookieStoreId)')


def test_new_tab():
    store = store_of(CONTAINER)
    open_popup()
    click('#identities-list .menu-item-name', CONTAINER)
    wait_popup_closed()
    wait_for(lambda: any(t['cookieStoreId'] == store
                         for t in tabs('{active: true, currentWindow: true}')),
             30, 'the new tab in the container')


def test_reopen():
    page = open_page('/reopen')
    assert page['cookieStoreId'] == 'firefox-default', page['cookieStoreId']
    open_popup()
    click('#reopen-site-in')
    click('#picker-identities-list tr', CONTAINER)
    wait_popup_closed()
    reopened = shown_tab(page['url'], store_of(CONTAINER))
    assert reopened['index'] == page['index'] + 1, (
        f'the page at {page["index"]} opened again at {reopened["index"]}')


def test_always_open():
    page = open_page('/always')
    assert page['cookieStoreId'] == 'firefox-default', page['cookieStoreId']
    open_popup()
    click('#always-open-in')
    click('#picker-identities-list tr', 'Work')
    wait_popup_closed()
    shown_tab(page['url'], WORK)
    rules = 'browser.contextualIdentities.querySiteAssociations({})'
    expected = [{'site': OTHER, 'cookieStoreId': WORK, 'includeSubdomains': False}]
    wait_for(lambda: in_background(rules) == expected, 30, 'the Traffic Control rule')
    assert in_settings(f'.{OTHER}'), 'Settings > Containers has no such rule'
    # A link from another app starts outside containers; the rule moves it.
    shown = open_page('/after')
    assert shown['cookieStoreId'] == WORK, shown['cookieStoreId']
    user_agents = Sites.user_agents['/after']
    assert all(DESKTOP_UA.fullmatch(ua) for ua in user_agents), \
        f'"Desktop site" is on, and the page was asked for as {user_agents}'
    child = f'www.{OTHER}'
    lookup = f"browser.contextualIdentities.getSiteAssociation({{site: '{child}'}})"
    assert in_background(lookup) is None
    in_background(f"browser.contextualIdentities.setSiteAssociation({{site: '{OTHER}',"
                  f" cookieStoreId: '{WORK}', includeSubdomains: true}})")
    assert in_background(lookup) == {**expected[0], 'includeSubdomains': True}
    url = f'https://{child}/subdomain'
    shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')
    shown_tab(url, WORK)


def test_open_in_reader_mode():
    # Firefox for Android accepts both values and loads the original URL.
    for flag in ('false', 'true'):
        url = f'https://{OTHER}/reader-{flag}'
        initial = in_background(f"browser.tabs.create({{url: '{url}', cookieStoreId: '{WORK}',"
                                f" openInReaderMode: {flag}}})")
        loaded = shown_tab(url, WORK)
        assert loaded['id'] == initial['id'], (initial, loaded)
        for tab in (initial, loaded):
            assert tab['isInReaderMode'] is False and tab['isArticle'] is False, tab


def test_delete():
    store = store_of(CONTAINER)
    assert any(t['cookieStoreId'] == store for t in tabs()), 'no tab in the container'
    open_popup()
    click('#manage-containers-link')
    click('#picker-identities-list tr', CONTAINER)
    click('#delete-container-button')
    click('#delete-container-ok-link')
    wait_for(lambda: not store_of(CONTAINER), 30, 'the container to go')
    assert not any(t['cookieStoreId'] == store for t in tabs()), "the container's tabs are open"
    close_popup()
    assert not in_settings(CONTAINER), 'Settings > Containers still has the container'


def clean_up():
    """Removes what a failed run leaves too: the rule, the container and the
    add-on."""
    if not shown(BACKGROUND):
        return
    for expression in (
            f"browser.contextualIdentities.removeSiteAssociation({{site: '{OTHER}'}})",
            f'browser.contextualIdentities.query({{name: {json.dumps(CONTAINER)}}})'
            '.then(found => Promise.all(found.map(container =>'
            ' browser.contextualIdentities.remove(container.cookieStoreId))))'):
        try:
            in_background(expression)
        except AssertionError as error:
            # The add-on must still go, or the next test has it.
            print(f'  clean-up: {error}')
    uninstall(ADDON_ID)
    wait_uninstalled(ADDON_ID)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    version = json.loads(urllib.request.urlopen(DETAILS, timeout=30).read())['current_version']
    Sites.xpi = urllib.request.urlopen(version['file']['url'], timeout=60).read()
    print(f'{NAME} {version["version"]}')
    failure = None
    with tempfile.TemporaryDirectory() as keys:
        spki = certificate(Path(keys))
        server = amo_user_agent_test.serve(Path(keys), Sites)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        rules = ', '.join(f'MAP {host} 127.0.0.1:{port}' for host in (AMO, OTHER, f'www.{OTHER}'))
        Path(keys, 'command-line').write_text(
            f'_ --host-resolver-rules="{rules}" --ignore-certificate-errors-spki-list={spki}\n')
        adb('push', str(Path(keys, 'command-line')), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}')
        # Stops the browser; its next start reads the command line.
        set_desktop_site({site: {'setting': 1} for site in SITES})
        clear_downloads([XPI])
        try:
            for test in (test_install, test_new_container, test_new_tab, test_reopen,
                         test_open_in_reader_mode, test_always_open, test_delete):
                failure = test.__name__
                test()
                print(f'{test.__name__} pass', flush=True)
            failure = None
        except AssertionError as error:
            print(f'{failure} FAIL: {error}')
        finally:
            shell(f'rm -f {COMMAND_LINE}')
            try:
                clean_up()
            finally:
                set_desktop_site({})
            clear_downloads([XPI])
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    sys.exit(1 if failure else 0)


if __name__ == '__main__':
    main()
