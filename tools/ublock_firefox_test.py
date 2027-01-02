#!/usr/bin/env python3
"""End-to-end test that the built-in uBlock Origin gets what it gets in Firefox, on the
emulator or a rooted device, with the browser installed there: the eight items that its
author's "uBlock Origin works best on Firefox" had until December 2026 (zakius/dubna#90), which
oganesson's tools/e2e/test_ubo_firefox.py tests on the desktop. Two newer ones, scriptlets as
declarative content scripts and the browser's own public suffix list, are missing in both
browsers (dubna's webextensions/README.md).

uBO turns most of them on only once it sees support, and says nothing when it doesn't. So
each item is checked twice: in uBO's own state, and in what reaches the local servers. A
check of blocking loads the same thing before the filter is there.

  1 CNAME: a filter for a host blocks the host's aliases, with uBO's default exceptions,
    and a host that a proxy resolves isn't looked up.
  2 ipaddress=: blocks a host by the addresses it resolves to.
  3 HTML filters: remove a script before it runs.
  4 replace=: changes the body that a page reads.
  5 Launch: after Android ended the browser, the restored tab's first requests wait for uBO.
  6 Pre-fetching: with "Disable pre-fetching" on, a page's hints cause no request or DNS
    query, and with it off they do.
  7 WebAssembly: uBO matches with its WebAssembly code.
  8 Incognito: uBO's incognito instance filters its first page, with the user's own lists.
    Android has no --incognito, so a link from another app opens the tab, in the running
    browser and then in one that it starts.

Two desktop checks stay there, since they test code that both browsers share: that an open
page follows a change of "Disable pre-fetching", and that uBO compiles the lists again which a
version without HTML and replace= filters had compiled.

The browser's only DNS is a local DNS over HTTPS server, so this covers Secure DNS too. It
is reached through `adb reverse`, as are the web servers, and the switch that accepts its
certificate is in a command line that only a userdebug build, as the emulator's, reads.
Each part starts from a fresh profile; the test saves the profile first and puts it back at
the end.

Usage: tools/ublock_firefox_test.py
"""
import base64
import http.server
import itertools
import json
import shlex
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from amo_user_agent_test import certificate
from close_tabs_on_exit_test import saved as tab_saved
from screenshots import ADB, DATA, DEVTOOLS_PORT, PACKAGE, UBLOCK, Devtools, adb, devtools, shell
from setup_test import COMMAND_LINE, SHARED_PREFS, fresh, start
from ublock_test import check, entry, evaluate, stop
from xpi_install_test import open_tab, targets, wait_for, wait_loaded

BACKUP = '/data/local/tmp/ublock-firefox-test-profile.tar'
A, CNAME = 1, 5
HTML = {'Content-Type': 'text/html', 'Cache-Control': 'no-store'}
JSON = {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4'
                       '2mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
IMAGE = (200, {'Content-Type': 'image/png', 'Cache-Control': 'no-store'}, PNG)
EMPTY = (200, HTML, b'<!doctype html><title>empty</title>')
ROUTES = {
    '/empty': EMPTY,
    '/picture.png': IMAGE,
    '/scripts': (200, HTML, b'<!doctype html><title>scripts</title>'
                            b'<script>window.adcode = true</script>'
                            b'<script>window.other = true</script>'),
    '/data.json': (200, JSON, b'{"kind": "ad"}'),
    '/other.json': (200, JSON, b'{"kind": "ad"}'),
    '/list.txt': (200, {'Content-Type': 'text/plain'},
                  # uBO compresses what is over 64 KiB, as this is once compiled.
                  b'! Title: test list\n/listed.png$image\n' + b''.join(
                      b'||filler%d.invalid^\n' % i for i in range(5000))),
    '/page': (200, HTML, b'<!doctype html><title>page</title>'
                         b'<img src="/listed.png"><img src="/allowed.png">'),
    '/listed.png': IMAGE,
    '/allowed.png': IMAGE,
}
ALIASES = {
    'alias.first.test': 'listed.test',
    'excepted.first.test': 'listed.test',
    'own.first.test': 'listed.first.test',
    'root.test': 'listed.test',
}
ADDRESSES = {'both.test': ['127.0.0.1', '127.0.0.2']}
# The test hosts speak plain HTTP.
PLAIN_HTTP = {'https_only_mode_enabled': False, 'https_first_mode_incognito_enabled': False}
# How long a request that must not go out gets to do so.
QUIET = 5
# The ways in which a page hints at another host, seen in the DNS queries, and at a page of
# the same one, seen in the requests: speculation rules for another origin need HTTPS.
HOST_HINTS = {'dns-prefetch', 'preconnect', 'prefetch', 'prerender', 'header-dns-prefetch',
              'header-preconnect', 'header-prefetch', 'early-hints'}
PATH_HINTS = {'rules-prefetch', 'rules-prerender'}
NUMBERS = itertools.count()


class WebServer(http.server.ThreadingHTTPServer):
    """Answers for every .test host, also as a proxy. `requests` lists the paths asked for."""

    daemon_threads = True

    def __init__(self):
        self.routes, self.requests = dict(ROUTES), []
        super().__init__(('127.0.0.1', 0), WebHandler)
        self.port = self.server_address[1]
        listen(self)

    def url(self, path, host='first.test'):
        return f'http://{host}:{self.port}{path}'


class WebHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        # A proxy gets the whole URL here.
        path = urllib.parse.urlsplit(self.path).path
        self.server.requests.append(path)
        status, headers, body = self.server.routes.get(path, (404, {}, b''))
        if '103' in headers:
            self.wfile.write(f'HTTP/1.1 103 Early Hints\r\nLink: {headers["103"]}\r\n\r\n'.encode())
            time.sleep(1)
        self.send_response(status)
        for name, value in headers.items():
            for each in value if isinstance(value, list) else [value]:
                if name != '103':
                    self.send_header(name, each)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class DnsServer(http.server.ThreadingHTTPServer):
    """DNS over HTTPS (RFC 8484). Every .test name is at 127.0.0.1, or at its ADDRESSES, or is
    an alias (CNAME) of the name that ALIASES gives it. No other name exists. `queries` lists
    the names asked for."""

    daemon_threads = True

    def __init__(self, folder):
        self.queries = []
        super().__init__(('127.0.0.1', 0), DnsHandler)
        self.port = self.server_address[1]
        certificate(folder)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / 'cert.pem', folder / 'key.pem')
        self.socket = context.wrap_socket(self.socket, server_side=True)
        listen(self)


class DnsHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_POST(self):
        query = self.rfile.read(int(self.headers['Content-Length']))
        labels, end = [], 12  # after the header
        while query[end]:
            labels.append(query[end + 1:end + 1 + query[end]].decode())
            end += 1 + query[end]
        kind, = struct.unpack_from('!H', query, end + 1)
        name = '.'.join(labels).lower()
        self.server.queries.append(name)
        exists, records = name.endswith('.test'), []
        if exists and name in ALIASES:
            records.append(record(name, CNAME, dns_name(ALIASES[name])))
            name = ALIASES[name]
        if exists and kind == A:
            records += [record(name, A, bytes(map(int, address.split('.'))))
                        for address in ADDRESSES.get(name, ['127.0.0.1'])]
        # A recursive resolver's answer: no error, or no such name.
        flags = 0x8180 if exists else 0x8183
        body = (query[:2] + struct.pack('!5H', flags, 1, len(records), 0, 0) + query[12:end + 5]
                + b''.join(records))
        self.send_response(200)
        self.send_header('Content-Type', 'application/dns-message')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def dns_name(name):
    return b''.join(bytes([len(label)]) + label.encode() for label in name.split('.')) + b'\0'


def record(owner, kind, data):
    return dns_name(owner) + struct.pack('!HHIH', kind, 1, 60, len(data)) + data


def listen(server):
    """Serves, at the same port of the device too."""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    adb('reverse', f'tcp:{server.port}', f'tcp:{server.port}')


def launch(dns, preferences=None, *switches):
    """The browser on a fresh profile that asks DNS, with PREFERENCES, and with SWITCHES here
    and at its later starts. Waits for uBO."""
    command_line = shlex.quote(' '.join(('_', '--ignore-certificate-errors', *switches)))
    shell(f'echo {command_line} > {COMMAND_LINE}; chmod 644 {COMMAND_LINE}')
    fresh(local_state={
        'browser_traffic': {'setup_finished': True},
        'dns_over_https': {'mode': 'secure',
                           'templates': f'https://127.0.0.1:{dns.port}/dns-query'},
    }, preferences={**PLAIN_HTTP, **(preferences or {})})
    ubo_page()


def ubo_page(incognito=False):
    """The background page of uBO's regular or INCOGNITO instance, once it filters. Both have
    the same address. uBO restarts itself on its first launch, so an evaluation can meet a page
    that goes away: Devtools then exits."""
    ready = ('!!self.µBlock?.readyToFilter && chrome.extension.inIncognitoContext === '
             + json.dumps(incognito))

    def find():
        for target in targets():
            if target['url'] != f'chrome-extension://{UBLOCK}/background.html':
                continue
            try:
                if evaluate(target, ready):
                    return target
            except (OSError, AssertionError, SystemExit):
                pass
        return None
    return wait_for(find, 60, f"uBO's {'incognito' if incognito else 'regular'} page to filter")


def ubo(expression):
    return evaluate(ubo_page(), expression)


def add_filters(*filters):
    ubo(f'µBlock.appendUserFilters({json.dumps(chr(10).join(filters))})')


def context_of(target_id):
    """The browser context of a page: the regular profile's or an incognito one."""
    browser = devtools()
    try:
        found = browser.call('Target.getTargetInfo', targetId=target_id)
    finally:
        browser.close()
    return found['targetInfo']['browserContextId']


def in_tab(url, expression):
    """EXPRESSION in a new tab at URL, which closes again: uBO remembers a tab's results for a
    few seconds."""
    browser = devtools()
    try:
        tab = browser.call('Target.createTarget', url=url)['targetId']
        page = f'ws://127.0.0.1:{DEVTOOLS_PORT}/devtools/page/{tab}'
        session = Devtools(page)
        try:
            wait_loaded(session, url)
        finally:
            session.close()
        value = evaluate({'webSocketDebuggerUrl': page}, expression)
        browser.call('Target.closeTarget', targetId=tab)
        return value
    finally:
        browser.close()


def loads(web, host, page='first.test'):
    """Whether an image from HOST loads in a page of the host PAGE."""
    image = web.url(f'/picture.png?{next(NUMBERS)}', host)
    return in_tab(web.url('/empty', page), f'''new Promise(done => {{
        const image = new Image();
        image.onload = () => done(true);
        image.onerror = () => done(false);
        image.src = {json.dumps(image)};
    }})''')


def check_loads(failures, what, web, hosts, expected, page='first.test'):
    wrong = [host for host in hosts if loads(web, host, page) != expected]
    check(failures, f'{what}{": not " + ", ".join(wrong) if wrong else ""}', not wrong)


def cname(failures, web):
    print('1: CNAME uncloaking', flush=True)
    check(failures, 'uBO uncloaks, with its default settings', ubo('''[
        vAPI.net.canUncloakCnames, vAPI.net.cnameUncloakEnabled, vAPI.net.cnameIgnore1stParty,
        vAPI.net.cnameIgnoreExceptions, vAPI.net.cnameIgnoreRootDocument]''') == [True] * 5)
    check_loads(failures, 'all load without a filter', web,
                ('alias.first.test', 'plain.first.test'), True)
    add_filters('||listed.test^', '||listed.first.test^', '||excepted.first.test^',
                '@@||excepted.first.test^')
    check_loads(failures, 'an alias of a blocked host is blocked', web, ['alias.first.test'], False)
    check_loads(failures, 'a host with an exception, and an alias in the same site, still load',
                web, ('plain.first.test', 'excepted.first.test', 'own.first.test'), True)
    check_loads(failures, "the page's own host may be an alias", web, ['root.test'], True,
                page='root.test')


def ip_address(failures, web):
    print('2: IP address filters', flush=True)
    blocked, others = ('both.test', 'loopback.test', 'lan.test'), ('plain.test', 'other.test')
    check_loads(failures, 'all load without a filter', web, blocked, True)
    add_filters('*$image,ipaddress=127.0.0.2', '||loopback.test^$image,ipaddress=loopback',
                '||lan.test^$image,ipaddress=lan', '||other.test^$image,ipaddress=10.0.0.1')
    check_loads(failures, 'hosts are blocked by their address', web, blocked, False)
    check_loads(failures, 'hosts at another address load', web, others, True)


def bodies(failures, web):
    print('3 and 4: HTML and response body filters', flush=True)
    check(failures, 'uBO can filter bodies', ubo(
        "[µBlock.canFilterResponseData, vAPI.webextFlavor.soup.has('html_filtering')]")
        == [True, True])

    def ran():
        return in_tab(web.url('/scripts'), '[window.adcode === true, window.other === true]')
    check(failures, 'both scripts run without a filter', ran() == [True, True])
    add_filters('first.test##^script:has-text(adcode)')
    check(failures, 'an HTML filter removes one before it runs', ran() == [False, True])

    def fetched(path):
        """The body, and whether it came as the server sent it: a filtered response has no
        Content-Length."""
        return in_tab(web.url('/empty'), f'''fetch('{path}').then(async response =>
            [await response.text(), response.headers.has('Content-Length')])''')
    check(failures, 'a body comes as it is without a filter',
          fetched('/data.json') == ['{"kind": "ad"}', True])
    # Without the host, which the port follows.
    add_filters('/data.json$replace=/ad/xx/')
    check(failures, 'replace= changes it', fetched('/data.json') == ['{"kind": "xx"}', False])
    check(failures, 'and no other one', fetched('/other.json') == ['{"kind": "ad"}', True])


def web_assembly(failures, web):
    print('7: WebAssembly', flush=True)
    check(failures, 'uBO may use it', ubo('vAPI.canWASM') is True)

    def enabled():
        # Two host name tries and the pattern trie. uBO doesn't wait for them.
        return ubo('''import('/js/static-net-filtering.js')
            .then(module => module.default.dump())''').count('WASM: enabled') == 3
    wait_for(enabled, 30, "WebAssembly in uBO's three tries")
    # With nothing to load it from, this is true only if it runs already.
    check(failures, 'the public suffix list runs it', ubo('''
        import('/lib/publicsuffixlist/publicsuffixlist.js')
            .then(module => module.default.enableWASM())''') is True)
    # One filter for each kind of trie.
    hosts = ('wasm.test', 'www.pattern.test')
    check_loads(failures, 'all load without a filter', web, hosts, True)
    add_filters('||wasm.test^', '.pattern.test:')
    check_loads(failures, 'it blocks by host and by pattern', web, hosts, False)
    check_loads(failures, 'and nothing else', web, ['unlisted.test'], True)


def proxied(failures, web, dns):
    print('1: CNAME uncloaking behind a proxy', flush=True)
    launch(dns, None, f'--proxy-server=http://127.0.0.1:{web.port}')
    add_filters('||listed.test^')
    dns.queries.clear()
    web.requests.clear()
    check_loads(failures, 'an alias of a blocked host loads', web, ['alias.first.test'], True)
    check(failures, 'through the proxy', '/picture.png' in web.requests)
    check(failures, 'and was not looked up',
          not any(name.endswith('first.test') for name in dns.queries))


def prefetching(failures, web, dns):
    print('6: pre-fetching', flush=True)
    # The browser's own setting allows it all, so only uBO's stops it. <link rel=prerender> also
    # needs third-party cookies allowed. Early Hints are for HTTP/2 and later by default, and
    # prerendering for devices with more memory than the emulator may have.
    launch(dns, {'net': {'network_prediction_options': 0}, 'profile': {'cookie_controls_mode': 0}},
           '--enable-features=EnableEarlyHintsOnHttp11', '--disable-features=Prerender2MemoryControls')

    def followed(name):
        """Opens a page, NAME, that hints in every way, and returns the ways that reached the
        network."""
        def url(way):
            return web.url('/hinted', f'{way}.{name}.test')
        for way in PATH_HINTS:
            web.routes[f'/{name}/{way}'] = EMPTY
        links = ''.join(f'<link rel="{way}" href="{url(way)}">'
                        for way in ('dns-prefetch', 'preconnect', 'prefetch', 'prerender'))
        rules = json.dumps({way.removeprefix('rules-'): [
            {'source': 'list', 'urls': [f'/{name}/{way}'], 'eagerness': 'immediate'}]
            for way in PATH_HINTS})
        web.routes[f'/{name}'] = (200, {
            **HTML,
            # A page may ask for DNS prefetching.
            'X-DNS-Prefetch-Control': 'on',
            'Link': [f'<{url("header-" + way)}>; rel={way}'
                     for way in ('dns-prefetch', 'preconnect', 'prefetch')],
        }, f'''<!doctype html><title>hints</title>{links}
            <link rel="preload" as="image" href="{url('preload')}">
            <script type="speculationrules">{rules}</script>'''.encode())
        web.routes[f'/{name}/early'] = (
            200, {**HTML, '103': f'<{url("early-hints")}>; rel=preconnect'}, b'')
        # Without attaching to the page: that turns prerendering off.
        browser = devtools()
        for path in (f'/{name}/early', f'/{name}'):
            browser.call('Target.createTarget', url=web.url(path))
        browser.close()
        # The page uses what it preloads, so Firefox's setting leaves preload alone. It shows
        # that the browser has read the page.
        wait_for(lambda: f'preload.{name}.test' in dns.queries, 30, 'the preload')
        time.sleep(QUIET)
        return ({way for way in HOST_HINTS if f'{way}.{name}.test' in dns.queries}
                | {way for way in PATH_HINTS if f'/{name}/{way}' in web.requests})

    check(failures, '"Disable pre-fetching" is on by default',
          ubo('µBlock.userSettings.prefetchingDisabled') is True)
    found = followed('off')
    check(failures, f'a page causes no request ahead of time: {sorted(found)}', not found)
    ubo("µBlock.changeUserSettings('prefetchingDisabled', false)")
    wait_for(lambda: ubo('''new Promise(done => chrome.privacy.network.networkPredictionEnabled
        .get({}, got => done(got.value)))'''), 30, 'the browser setting to follow uBO')
    missing = (HOST_HINTS | PATH_HINTS) - followed('on')
    check(failures, f'it does with the setting off: not {sorted(missing)}', not missing)


def page_loaded_unfiltered(web):
    """Loads the test page in a regular tab, whose images no filter blocks yet."""
    in_tab(web.url('/page'), 'document.readyState')
    wait_for(lambda: {'/allowed.png', '/listed.png'} <= set(web.requests), 30, 'both images')


def wait_listeners_saved():
    """Waits until the browser has saved the listeners that requests wait for at its next start
    (dubna's firefox_web_request_start.cc): the test stops it in a way that loses what it
    hasn't."""
    wait_for(lambda: (entry() or {}).get('firefox_web_request_listeners'), 30,
             "uBO's listeners to be saved")


def first_page_filtered(failures, web, what):
    wait_for(lambda: '/allowed.png' in web.requests, 60, 'the allowed image')
    time.sleep(QUIET)
    check(failures, what, '/listed.png' not in web.requests)


def restored_tab(failures, web, dns):
    print('5: launch', flush=True)
    launch(dns)
    # uBO's "Suspend network activity until all filter lists are loaded" is on by default where
    # uBO can hold requests.
    check(failures, 'uBO can hold requests', ubo('''[vAPI.Net.canSuspend(),
        µBlock.userSettings.suspendUntilListsAreLoaded]''') == [True, True])
    page_loaded_unfiltered(web)
    add_filters('/listed.png$image')
    url = web.url('/page')
    open_tab(url)
    wait_for(lambda: any(t['url'] == url and t.get('title') == 'page' for t in targets()), 30,
             'the page')
    shell('input keyevent KEYCODE_HOME')
    wait_for(lambda: tab_saved(url), 30, 'the tab to be saved')
    wait_listeners_saved()
    time.sleep(3)  # the rest of the tabs' files
    stop()
    web.requests.clear()
    start()
    first_page_filtered(failures, web, 'the restored tab is filtered from its first request')


def incognito(failures, web, dns):
    print('8: incognito', flush=True)
    launch(dns)
    page_loaded_unfiltered(web)
    test_list = web.url('/list.txt')
    ubo(f'''µBlock.applyFilterListSelection({{toImport: {json.dumps(test_list)}}});
        µBlock.loadFilterLists()''')
    # uBO writes down which lists it has a few seconds later.
    wait_for(lambda: ubo(f'''import('/js/cachestorage.js')
        .then(module => module.default.get('assetCacheRegistry'))
        .then(bin => {json.dumps(f'compiled/{test_list}')} in (bin?.assetCacheRegistry ?? {{}}))'''),
        30, 'uBO to keep the compiled list')
    wait_listeners_saved()
    stop()
    # Settings' switch that opens links from other apps in incognito.
    shell(f'''sed -i 's#</map>#<boolean name="tennessine.outside_links_in_incognito" '''
          f'''value="true" /></map>#' {SHARED_PREFS};'''
          f' chown "$(stat -c %u:%g {DATA})" {SHARED_PREFS};'
          f' chcon "$(stat -c %C {DATA})" {SHARED_PREFS}')
    start()
    ubo_page()

    def first_page(what):
        web.requests.clear()
        # Its own address, as the browser may keep an earlier tab.
        url = web.url(f'/page?{next(NUMBERS)}')
        open_tab(url)
        first_page_filtered(failures, web, f'{what}: its first page is filtered')
        # The list came from the storage that both instances share, not from its server again.
        check(failures, f'{what}: with the stored list', '/list.txt' not in web.requests)
        page = ubo_page(incognito=True)
        tab = next(t for t in targets() if t['url'] == url)
        check(failures, f"{what}: in incognito, with uBO's incognito instance",
              context_of(tab['id']) == context_of(page['id']) != context_of(ubo_page()['id']))
        check(failures, f"{what}: the incognito instance has the user's list", evaluate(
            page, f'µBlock.selectedFilterLists.includes({json.dumps(test_list)})') is True)
        key = json.dumps(f'cache/compiled/{test_list}')
        check(failures, f'{what}: stored compressed', evaluate(page, f'''
            new Promise(done => chrome.storage.local.get({key}, done))
                .then(bin => bin[{key}]?.slice(0, 9))''') == 'UOSC/lz4_')

    first_page('a tab in the running browser')
    stop()
    first_page('a tab that starts the browser')


def restore_profile():
    """Puts the saved profile back. The backup, its only copy until then, goes last: each step
    raises when it fails."""
    shell(f'am force-stop {PACKAGE}; rm -f {COMMAND_LINE}')
    shell(f'find {DATA} -mindepth 1 -delete')
    shell(f'tar -C {DATA} -xpf {BACKUP}')
    shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
    shell(f'rm -f {BACKUP}')


def main():
    adb('root')
    adb('wait-for-device', timeout=30)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back; see'
                 ' traffic_test.py for how to restore it.')
    stop()
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    failures, servers = [], []
    try:
        with tempfile.TemporaryDirectory() as folder:
            servers += [web := WebServer(), dns := DnsServer(Path(folder))]
        launch(dns)
        cname(failures, web)
        ip_address(failures, web)
        bodies(failures, web)
        web_assembly(failures, web)
        proxied(failures, web, dns)
        restored_tab(failures, web, dns)
        prefetching(failures, web, dns)
        incognito(failures, web, dns)
    finally:
        restore_profile()
        for server in servers:
            subprocess.run([ADB, 'reverse', '--remove', f'tcp:{server.port}'], capture_output=True)
            server.shutdown()
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
