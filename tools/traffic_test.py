#!/usr/bin/env python3
"""End-to-end test of what the browser downloads by itself (Settings > Privacy
and security > Browser traffic), on the emulator or a rooted device, with the
browser installed there. It needs the internet.

Seven runs, each on a fresh profile, each with a net log (--log-net-log) and
about two and a half minutes long: the new tab page, then example.com, then a
local page with an ad that the filter lists uBlock Origin bundles block (a
script EasyList blocks by its path). uBO is built in: it must block the ad in
every run but the DRM one, so the server must not see the ad's request.

  Setup not finished: a fresh profile, as installed. Setup opens over the
  first tab and stays open; until it is finished, every row is held: only the
  page and the search engine, as Shut in, and uBO blocks with the lists it
  bundles and fetches nothing, the Polish ones it picks too.
  Defaults (Direct, setup finished): the hosts must be the page, the search engine, and what
  the rows download directly: uBlock Origin's filter lists, component updates
  (certificates), and Chrome Web Store update checks. Nothing from GitHub's
  releases: uBO is no longer downloaded. No Widevine: MediaDrm provisions
  only once a page asks for DRM.
  Shut in: only the page and the search engine. uBO blocks with the lists it
  bundles and fetches nothing. The browser is in Polish, so uBO also picks
  Polish lists it doesn't bundle, which must wait.
  Shut in, lists updated: Shut in, in Polish, and 30 s in, the test taps
  "Update uBlock Origin's filter lists" in Settings > Privacy and security > Browser
  traffic. Then uBO, and nothing else, fetches its lists, the Polish ones too.
  Through my server: every row that can goes through a local stand-in for
  helium-services, reached through `adb reverse`: only the page, the search
  engine and the server. uBO's catalog of lists and the lists come from the
  server, which fetches them from their sources as helium-services does.
  Shut in, server set: Shut in chosen after Through my server, so the routes
  still go to the server: as Shut in, and uBO asks the server for nothing.
  DRM page: what the defaults allow, and MediaDrm provisioning, which the
  page's request for Widevine starts. A local page makes a Widevine session
  and a license request; it must get that far, in the same page, with no
  reload.

Every run must get an answer from the page, the defaults run from the
component update server for the certificates, and the runs where uBO updates
its lists from a list host or the server: without them the run proves
nothing, or the certificates row never checks. An answer is any HTTP
response; the test doesn't read it.
Hosts under qjz9zk, which domain substitution leaves and the browser blocks,
are listed apart. The net logs and the connections stay in work/traffic-test/.

The net log sees only Chromium's network stack. So that Java's own fetchers
(the variations seed, Omaha, the connectivity check) are seen too, every
connection the browser's uid opens is tagged with a connmark value of this
test's own and read from the kernel's connection tracking table during the
run: each must be a socket the net log shows (by its local address and port),
a connect attempt it logs that failed (IPv6 racing IPv4, which logs no local
address), or a DNS query, which the system sends for the browser. What the
browser connects to in the last 15 seconds of a run, while its net log
reaches the file, isn't checked. Each run starts the browser as its first
start does, with no flags but the net log's; but the first, each has setup
finished in Local State.

The test saves the profile first and puts it back at the end, and removes
the command line. With APK, it first installs
that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/traffic_test.py [APK] [--run NAME]
"""
import argparse
from collections import Counter
import configparser
import hashlib
import http.server
import ipaddress
import json
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

from screenshots import ADB, DATA, PACKAGE, SETTINGS, UBLOCK, adb, shell
from xpi_install_test import shows_text, tap_text, wait_for

# The browser reads it on a userdebug build (AndroidInfo.isDebugAndroid());
# SELinux keeps apps out of /data/local itself.
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
NET_LOG = f'{DATA}/cache/net.json'
BACKUP = '/data/local/tmp/traffic-test-profile.tar'
KEEP = Path(__file__).resolve().parent.parent / 'work/traffic-test'
PAGE = 'example.com'
# Long enough for the component updater's first check, MediaDrm's
# pre-provisioning (1 min after startup, if a page ever asked) and uBO's first
# list updates.
RUN_SECONDS = 150
# The connmark bits that tag the browser's connections, with a value of each
# test's own: Android saves its socket marks in the low 20 bits only. A test
# stopped by a kill leaves its rule, which tags the browser's connections of
# whatever runs next, and the kernel keeps a closed one 2 minutes: with
# another value, they don't count. The kernel keeps a closed TCP connection
# at least 10 s and an unanswered UDP one 30 s, so a read every POLL_SECONDS
# sees them all but one refused at once by a reset, which carried no data.
MARK_BITS = 0xff << 21
POLL_SECONDS = 3
DNS_PORTS = {53, 853}
# The browser writes its net log to the file some seconds after the events:
# it stays open this long after the last checked read of its connections, so
# the log has them all. What it connects to meanwhile isn't checked.
FLUSH_SECONDS = 15

SEARCH_ENGINE = {'duckduckgo.com'}
# What the rows of the Direct preset download, by host, or by host and path.
DIRECT = {
    'update.googleapis.com': 'component update checks',
    'dl.google.com': 'component downloads',
    'clients2.google.com': 'Chrome Web Store update checks',
    'clients2.googleusercontent.com': 'Chrome Web Store downloads',
}
DIRECT_SUFFIXES = {'.gvt1.com': 'component downloads'}
# Widevine's own hosts: MediaDrm provisioning, and Widevine's servers. Only
# after a page asked for DRM.
WIDEVINE = ('www.googleapis.com', '/certificateprovisioning/')
WIDEVINE_SUFFIX = '.widevine.com'
# The DRM run's page: it asks for Widevine as players do, then makes a session
# and a license request, which needs a provisioned MediaDrm, and tells the
# local server how far it got. A Widevine PSSH box with one key ID.
DRM_PORT = 8124
DRM_PAGE = b"""<!doctype html><title>DRM</title><script>
const report = state => fetch('/result?' + encodeURIComponent(state));
const pssh = Uint8Array.from(atob(
  'AAAANHBzc2gAAAAA7e+LqXnWSs6jyCfc1R0h7QAAABQIARIQEjRWeJCrze8SNFZ4kKvN7w=='),
  c => c.charCodeAt(0));
(async () => {
  try {
    const access = await navigator.requestMediaKeySystemAccess('com.widevine.alpha', [{
      initDataTypes: ['cenc'],
      videoCapabilities: [{contentType: 'video/mp4; codecs="avc1.42E01E"'}],
    }]);
    report('access');
    const session = (await access.createMediaKeys()).createSession();
    session.addEventListener('message', () => report('license request'));
    await session.generateRequest('cenc', pssh);
  } catch (error) {
    report(`${error.name}: ${error.message}`);
  }
})();
</script>"""
# The ad: a script that EasyList, which uBO bundles, blocks by its path
# ("/prebid-library.js"). The page server sees its request if uBO lets it go.
AD_PATH = '/prebid-library.js'
AD_PAGE = f'<!doctype html><title>Ad</title><script src="{AD_PATH}"></script>'.encode()
AD_SECONDS = 75
# Browser traffic in Local State (components/browser_traffic). Setup finished
# with its defaults, Direct:
FINISHED = {'browser_traffic': {'setup_finished': True}}
# Shut in: every row downloads on request (1), and the server is checked on
# request (1).
SHUT_IN = {'browser_traffic': {
    **{row: {'download': 1} for row in ('certificates', 'drm', 'extensions', 'content_blocker')},
    'health_check': 1,
    'setup_finished': True,
}}
# Through my server: every row that can goes through the server (route 1), all
# automatic. DRM can't.
SERVER_PORT = 8125
THROUGH_SERVER = {'browser_traffic': {
    'server': f'http://localhost:{SERVER_PORT}',
    **{row: {'download': 0, 'route': 1} for row in ('certificates', 'extensions', 'content_blocker')},
    'setup_finished': True,
}}
# Shut in chosen after Through my server: the routes stay, downloads on request.
SHUT_IN_WITH_SERVER = {'browser_traffic': {
    **THROUGH_SERVER['browser_traffic'],
    **{row: {'download': 1, 'route': 1} for row in ('certificates', 'extensions', 'content_blocker')},
    'drm': {'download': 1},
    'health_check': 1,
}}
TRAFFIC_SETTINGS = 'org.chromium.chrome.browser.browser_traffic.BrowserTrafficSettings'
# The button that updates uBO's lists, and its answer, in Polish: the Shut in
# runs' language (REGIONAL_LOCALE below), dubna's translation.
UPDATE_LISTS = 'Zaktualizuj listy filtrów uBlock Origin'
UPDATING = 'uBlock Origin je aktualizuje'
UPDATE_SECONDS = 30
# The catalog of lists the server stand-in rewrites, as helium-services does
# with the one of its uBO release: that of the uBO tennessine builds in.
CATALOG = 'https://raw.githubusercontent.com/imputnet/uBlock/refs/tags/{}/assets/assets.json'
# The Shut in runs' language (the app's, as Android's per-app language sets it),
# and the host of a list uBO picks for it that it doesn't bundle (POL-3).
REGIONAL_LOCALE = 'pl-PL'
REGIONAL_HOST = 'hole.cert.pl'


def hosts_of(net_log):
    """From NET_LOG: the hosts its events name, as {host: {path, ...}}; the
    hosts of uBO's own requests; and the hosts that answered. A request's URL
    and initiator are in the begin event of its URL_REQUEST_START_JOB, one for
    each URL it fetches, redirects too; the end event carries a net_error if
    the job failed. The hosts of other events (DNS lookups, connections,
    preconnects) count only when no request names them, so a host uBO asked
    for counts as uBO's. Each event is a line; the last one may be cut off, as
    the browser is stopped, not closed."""
    types = json.loads(re.search(r'"logEventTypes":\s*(\{[^}]*\})', net_log)[1])
    seen, ublock, other, answered, job_host = {}, set(), set(), set(), {}
    for line in net_log.splitlines():
        try:
            event = json.loads(line.rstrip(','))
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or 'type' not in event:
            continue
        params = event.get('params') or {}
        if event['type'] != types['URL_REQUEST_START_JOB']:
            for _, value in re.findall(r'"(url|host)":\s*"([^"]+)"', line):
                other.add(web_host(value))
            continue
        source = (event.get('source') or {}).get('id')
        if 'url' not in params:
            host = job_host.pop(source, None)
            if host and 'net_error' not in params:
                answered.add(host)
            continue
        host = web_host(params['url'])
        if not host:
            continue
        job_host[source] = host
        if UBLOCK in params.get('initiator', ''):
            ublock.add(host)
        else:
            seen.setdefault(host, set()).add(urlsplit(params['url']).path)
    for host in other - seen.keys() - ublock - {None}:
        seen[host] = {''}
    return seen, ublock, answered


def web_host(value):
    """The host of a web URL or of a bare host[:port]; None for anything else."""
    if '://' not in value:
        if not re.fullmatch(r'[\w.-]+(:\d+)?', value):
            return None
        value = f'//{value}'
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ('', 'http', 'https', 'ws', 'wss'):
        return None
    return host


def is_widevine(host, paths):
    return host.endswith(WIDEVINE_SUFFIX) or host == WIDEVINE[0] and all(
        not p or p.startswith(WIDEVINE[1]) for p in paths)


def why_allowed(host, paths, defaults, drm):
    if host == PAGE:
        return 'the page'
    if host == 'localhost':
        return 'the local pages, or the server'
    if host in SEARCH_ENGINE:
        return 'the search engine'
    if is_widevine(host, paths):
        return 'MediaDrm provisioning, for the page' if drm else None
    if not defaults:
        return None
    if host in DIRECT:
        return DIRECT[host]
    for suffix, what in DIRECT_SUFFIXES.items():
        if host.endswith(suffix):
            return what
    return None


def unused_mark():
    """A value in MARK_BITS that no connection in the table has, at random: a
    read of the table can miss entries, and a killed test's value is then
    unlikely to come again."""
    used = {int(mark) & MARK_BITS
            for mark in re.findall(r' mark=(\d+)', shell('cat /proc/net/nf_conntrack'))}
    return random.choice([n << 21 for n in range(1, 256) if n << 21 not in used])


def mark_connections(uid, mark):
    """Tags the connections of UID with MARK in MARK_BITS, or with None stops
    tagging them. Any earlier rule for UID goes first: a test stopped by a
    kill leaves its rule."""
    for iptables in ('iptables', 'ip6tables'):
        for rule in shell(f'{iptables} -t mangle -S OUTPUT').splitlines():
            if f' --uid-owner {uid} ' in rule and ' -j CONNMARK ' in rule:
                shell(f'{iptables} -t mangle {rule.replace("-A ", "-D ", 1)}')
        if mark:
            shell(f'{iptables} -t mangle -I OUTPUT -m owner --uid-owner {uid}'
                  f' -j CONNMARK --set-xmark {mark:#x}/{MARK_BITS:#x}')


def tagged_connections(mark):
    """The connections in the kernel's connection tracking table tagged with
    MARK, as {(protocol, source, source port, destination, destination
    port)}, by their original direction, which comes first on each line."""
    found = set()
    for line in shell('cat /proc/net/nf_conntrack').splitlines():
        found_mark = re.search(r' mark=(\d+)', line)
        ports = re.search(r' sport=(\d+) dport=(\d+)', line)
        if not found_mark or int(found_mark[1]) & MARK_BITS != mark or not ports:
            continue
        source = re.search(r' src=(\S+)', line)[1]
        destination = re.search(r' dst=(\S+)', line)[1]
        found.add((line.split()[2], ipaddress.ip_address(source).compressed,
                   int(ports[1]), ipaddress.ip_address(destination).compressed,
                   int(ports[2])))
    return found


def address_and_port(value):
    """(address, port) from "1.2.3.4:5" or "[::1]:5"; None for anything else."""
    match = re.fullmatch(r'\[?([0-9a-fA-F:.]+?)\]?:(\d+)', value)
    try:
        return ipaddress.ip_address(match[1]).compressed, int(match[2])
    except (TypeError, ValueError):
        return None


def addresses_of(net_log):
    """Every address and port the net log names, as {(address, port)}: its
    sockets' local ones among them."""
    found = {address_and_port(value)
             for value in re.findall(r'"(\[?[0-9a-fA-F:.]+\]?:\d+)"', net_log)}
    return found - {None}


def failed_attempts_of(net_log):
    """The TCP connect attempts the net log shows that failed, which log no
    local address, as a Counter of their destinations, (address, port). A
    failed attempt ends with an error; an unfinished one doesn't end."""
    types = json.loads(re.search(r'"logEventTypes":\s*(\{[^}]*\})', net_log)[1])
    unfinished = {}
    failed = Counter()
    for line in net_log.splitlines():
        try:
            event = json.loads(line.rstrip(','))
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get('type') != types['TCP_CONNECT_ATTEMPT']:
            continue
        socket = event['source']['id']
        params = event.get('params') or {}
        if event.get('phase') == 1:
            unfinished[socket] = address_and_port(params.get('address', ''))
        elif event.get('phase') == 2 and socket in unfinished:
            destination = unfinished.pop(socket)
            if 'os_error' in params or 'net_error' in params:
                failed[destination] += 1
    failed.update(unfinished.values())
    return failed


def outside_of(net_log, connections):
    """The CONNECTIONS the net log doesn't account for: not a DNS query, not
    one of its sockets by local address, and not one of its failed connect
    attempts to that destination."""
    known, failed = addresses_of(net_log), failed_attempts_of(net_log)
    outside = []
    for connection in sorted(connections):
        protocol, source, port, destination, destination_port = connection
        if destination_port in DNS_PORTS or (source, port) in known:
            continue
        if protocol == 'tcp' and failed[(destination, destination_port)] > 0:
            failed[(destination, destination_port)] -= 1
        else:
            outside.append(connection)
    return outside


def wipe():
    """Empties the browser's data folder: a fresh profile. Not pm clear, which
    also takes the browser's downloads in MediaStore from it, so that its
    later downloads of those names fail."""
    shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')


def label(paths):
    """Gives PATHS, which root wrote, the SELinux label of the app's data
    folder. Without it they keep root's categories, which the browser can't
    read, and restorecon -R passes them over."""
    context = shell(f'stat -c %C {DATA}').strip()
    shell(f'chcon -R {context} {paths}')


def serve_pages():
    """The local pages, at DRM_PORT on the device: the DRM page and the ad page. The server's
    `results` lists what the DRM page reported, in order, and its `paths` every
    path asked for."""
    results, paths = [], []
    pages = {'/drm.html': DRM_PAGE, '/ad.html': AD_PAGE}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path, _, query = self.path.partition('?')
            paths.append(path)
            if path == '/result':
                results.append(urllib.parse.unquote(query))
            self.send_response(200 if path in (*pages, '/result') else 404)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(pages.get(path, b''))

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.results, server.paths = results, paths
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def ublock_version():
    """The uBlock Origin release tennessine builds in (helium/deps.ini)."""
    deps = configparser.ConfigParser()
    deps.read(Path(__file__).resolve().parent.parent / 'helium/deps.ini')
    return deps['ublock_origin']['version']


def serve_helium_services():
    """A stand-in for helium-services, at SERVER_PORT on the device: its
    connectivity check, and its uBO list mirror (svc/ubo), which serves a
    catalog of lists whose addresses are its own, and each list from its
    sources. Like it, the stand-in fetches them itself, here on the host: the
    device sees only the server. Paths next to a list's (its !#include files)
    come from next to its source. Anything else is 404. The server's `paths`
    lists every path asked for."""
    base = f'http://localhost:{SERVER_PORT}/ubo/'
    catalog = json.loads(urllib.request.urlopen(CATALOG.format(ublock_version()),
                                                timeout=30).read())
    sources = {}
    for asset_id, asset in catalog.items():
        urls = asset.get('contentURL') or []
        urls = [urls] if isinstance(urls, str) else urls
        urls = urls + (asset.pop('cdnURLs', None) or [])
        asset.pop('patchURLs', None)
        if asset_id == 'assets.json':
            asset['contentURL'] = base + 'assets.json'
            continue
        remote = [u for u in urls if u.startswith(('http://', 'https://'))]
        local = [u for u in urls if u.startswith('assets/')]
        if not remote:
            continue
        name = Path(urlsplit(remote[0]).path).name
        key = f'{asset_id}/{hashlib.sha256(remote[0].encode()).hexdigest()[:16]}/' + (
            name if name.endswith(('.txt', '.dat')) else 'filters.txt')
        asset['contentURL'] = [base + key, *local] if local else base + key
        sources[key] = remote[0]
    catalog_json = json.dumps(catalog).encode()
    paths = []

    def source_of(path):
        if path in sources:
            return sources[path]
        folder, _, name = path.rpartition('/')
        for key, url in sources.items():
            if key.rpartition('/')[0] == folder:
                return urllib.parse.urljoin(url, name)
        return None

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            paths.append(path)
            body, status = b'', 404
            if path == '/connectivitycheck':
                status = 204
            elif path == '/ubo/assets.json':
                body, status = catalog_json, 200
            elif path.startswith('/ubo/') and (url := source_of(path[len('/ubo/'):])):
                try:
                    body, status = urllib.request.urlopen(url, timeout=30).read(), 200
                except OSError:
                    status = 502
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.paths = paths
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def update_lists_now():
    """Taps "Update uBlock Origin's filter lists" in Settings > Privacy and security >
    Browser traffic, the content-blocker row's, scrolling down to it."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {TRAFFIC_SETTINGS}')
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())

    def tapped():
        if tap_text(UPDATE_LISTS):
            return True
        shell(f'input swipe {width // 2} {height * 3 // 4} {width // 2} {height // 4} 300')
        return False

    wait_for(tapped, 30, UPDATE_LISTS)
    wait_for(lambda: shows_text(UPDATING), 10, 'the update to start')


def run(name, local_state, mark, earlier, url, steps):
    """A fresh profile, with LOCAL_STATE written before its first start, and
    the browser open for RUN_SECONDS, opening URL after 15 s and doing STEPS,
    {seconds into the run: function}; returns the net log's text and the
    browser's connections, those tagged with MARK. EARLIER has the
    connections already seen, which the kernel still lists for a while; this
    run's are added to it."""
    wipe()
    uid = shell(f'stat -c %u {DATA}').strip()
    shell(f'mkdir -p -m 771 {DATA}/app_chrome {DATA}/cache')
    if local_state:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'Local State')
            path.write_text(json.dumps(local_state))
            adb('push', str(path), f'{DATA}/app_chrome/Local State')
        shell(f"chmod 600 '{DATA}/app_chrome/Local State'")
    shell(f'chown -R {uid}:{uid} {DATA}/app_chrome {DATA}/cache')
    label(f'{DATA}/app_chrome {DATA}/cache')
    shell(f'echo "_ --log-net-log={NET_LOG} --net-log-capture-mode=Default"'
          f' > {COMMAND_LINE}; chmod 644 {COMMAND_LINE}')
    print(f'{name}: {RUN_SECONDS} s', flush=True)
    # A read of the table can miss entries: the earlier runs' connections
    # count as seen as long as the test runs.
    earlier |= tagged_connections(mark)
    # Each connection, with the seconds into the run when it was first seen.
    connections = {}
    start = time.time()
    # The new tab page first: a fresh profile opens it from the launcher.
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    steps = {15: lambda: open_url(url), **steps}
    while time.time() < start + RUN_SECONDS:
        time.sleep(POLL_SECONDS)
        for connection in tagged_connections(mark) - earlier:
            connections.setdefault(connection, round(time.time() - start))
        for seconds in sorted(steps):
            if time.time() >= start + seconds:
                steps.pop(seconds)()
    flushed = time.time() + FLUSH_SECONDS
    while time.time() < flushed:
        time.sleep(POLL_SECONDS)
        earlier |= tagged_connections(mark)
    shell(f'am force-stop {PACKAGE}')
    earlier |= tagged_connections(mark) | set(connections)
    shell(f'rm -f {COMMAND_LINE}')
    path = KEEP / f'{name.replace(" ", "-")}.json'
    adb('pull', NET_LOG, str(path))
    path.with_suffix('.connections.json').write_text(
        json.dumps(sorted([*connection, seconds] for connection, seconds in connections.items())))
    return path.read_text(errors='replace'), connections


def set_locale(locale):
    """The browser's language, '' for the system's."""
    shell(f'cmd locale set-app-locales {PACKAGE}' + (f' --locales {locale}' if locale else ''))


def open_url(url):
    shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')


def check(name, net_log, connections, defaults, drm, lists):
    """Prints the run's hosts and connections; returns its failures. LISTS is
    where uBO may fetch its lists: 'anywhere', 'server' (localhost) or
    'nowhere'; it must get an answer unless 'nowhere'."""
    seen, ublock, answered = hosts_of(net_log)
    failures = []
    for host in sorted(seen):
        if host.endswith('.qjz9zk'):
            continue
        what = why_allowed(host, seen[host], defaults, drm)
        paths = ', '.join(sorted(p for p in seen[host] if p)[:3])
        why_not = ('Widevine, with no page asking for DRM' if is_widevine(host, seen[host])
                   else 'not allowed')
        print(f'  {"ok  " if what else "FAIL"} {host} ({what or why_not}) {paths}')
        if not what:
            failures.append(f'{name}: {host} {paths}')
    for host in sorted(ublock):
        ok = lists == 'anywhere' or lists == 'server' and host == 'localhost'
        print(f'  {"ok  " if ok else "FAIL"} {host} (uBlock Origin\'s filter lists)')
        if not ok:
            failures.append(f'{name}: {host}, from uBlock Origin')
    if lists != 'nowhere' and not ublock & answered:
        print('  FAIL uBlock Origin got no answer for its lists')
        failures.append(f'{name}: no lists for uBlock Origin')
    blocked = sorted(h for h in seen if h.endswith('.qjz9zk'))
    if blocked:
        print(f'  blocked in the browser: {", ".join(blocked)}')
    # Without these the run proves nothing (the device was offline, the log
    # was cut short, or the browser never got going), or the certificates row
    # never checks.
    expected = (['localhost', WIDEVINE[0]] if drm else [PAGE]) + (
        ['update.googleapis.com'] if defaults else [])
    for host in expected:
        if host not in answered:
            print(f'  FAIL {host} never answered a request')
            failures.append(f'{name}: no answer from {host}')
    # The page's own connection at least is one of the net log's sockets:
    # without one, the connections weren't tagged and the check proves nothing.
    known = addresses_of(net_log)
    if not any((source, port) in known for _, source, port, _, _ in connections):
        print('  FAIL no connection of the browser\'s uid is a socket in the net log')
        failures.append(f'{name}: no tagged connection')
    outside = outside_of(net_log, connections)
    print(f'  {len(connections)} connections of the browser\'s uid,'
          f' {len(outside)} outside the net log')
    for connection in outside:
        protocol, _, port, destination, destination_port = connection
        print(f'  FAIL {protocol} {destination}:{destination_port} (local port {port},'
              f' at {connections[connection]} s) outside Chromium\'s network stack')
        failures.append(f'{name}: {protocol} {destination}:{destination_port},'
                        ' outside the net log')
    return failures


def check_ad(name, paths):
    """uBO blocked the ad page's ad: the page server saw the page, not the ad."""
    if '/ad.html' not in paths:
        print('  FAIL the ad page never loaded')
        return [f'{name}: no ad page']
    if AD_PATH in paths:
        print(f'  FAIL uBlock Origin let the ad through ({AD_PATH})')
        return [f'{name}: ad not blocked']
    print(f'  ok   uBlock Origin blocked the ad ({AD_PATH})')
    return []


def check_server(name, paths):
    """uBO took its catalog and lists from the server."""
    lists = sorted({p for p in paths if p.startswith('/ubo/') and p != '/ubo/assets.json'})
    print(f'  the server served {len(paths)} requests: uBO\'s catalog'
          f' {"once or more" if "/ubo/assets.json" in paths else "never"},'
          f' {len(lists)} lists or parts')
    failures = []
    if '/ubo/assets.json' not in paths:
        failures.append(f'{name}: uBO never asked the server for its catalog')
    if not lists:
        failures.append(f'{name}: uBO never asked the server for a list')
    for failure in failures:
        print(f'  FAIL {failure.split(": ", 1)[1]}')
    return failures


def check_server_unused(name, paths):
    """uBO asked the server for nothing."""
    asked = sorted({p for p in paths if p.startswith('/ubo/')})
    if asked:
        print(f'  FAIL uBlock Origin asked the server for {", ".join(asked[:3])}')
        return [f'{name}: uBO asked the server']
    print('  ok   uBlock Origin asked the server for nothing')
    return []


AD = {AD_SECONDS: lambda: open_url(f'http://localhost:{DRM_PORT}/ad.html')}
# {name: (Local State, URL, steps, where uBO may fetch its lists)}
RUNS = {
    'setup not finished': (None, f'https://{PAGE}/', AD, 'nowhere'),
    'defaults': (FINISHED, f'https://{PAGE}/', AD, 'anywhere'),
    'shut in': (SHUT_IN, f'https://{PAGE}/', AD, 'nowhere'),
    'shut in, lists updated': (SHUT_IN, f'https://{PAGE}/',
                               {UPDATE_SECONDS: update_lists_now, **AD}, 'anywhere'),
    'through my server': (THROUGH_SERVER, f'https://{PAGE}/', AD, 'server'),
    'shut in, server set': (SHUT_IN_WITH_SERVER, f'https://{PAGE}/', AD, 'nowhere'),
    'drm page': (FINISHED, f'http://localhost:{DRM_PORT}/drm.html', {}, 'anywhere'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    parser.add_argument('--run', choices=RUNS, help='only this run (default: all, one by one)')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back.'
                 f' Restore it as root (am force-stop {PACKAGE}; find {DATA} -mindepth 1'
                 f' -delete; tar -C {DATA} -xpf {BACKUP}; chcon -R "$(stat -c %C {DATA})"'
                 f' {DATA}) or delete it.')
    KEEP.mkdir(parents=True, exist_ok=True)
    shell(f'am force-stop {PACKAGE}')
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    failures = []
    uid = shell(f'stat -c %u {DATA}').strip()
    earlier = set()
    pages = helium_services = None
    try:
        pages = serve_pages()
        helium_services = serve_helium_services()
        # The device's ports, to free ones on the host: another device's run may be on it.
        for port, server in ((DRM_PORT, pages), (SERVER_PORT, helium_services)):
            adb('reverse', f'tcp:{port}', f'tcp:{server.server_address[1]}')
        mark = unused_mark()
        mark_connections(uid, mark)
        for name in [args.run] if args.run else RUNS:
            local_state, url, steps, lists = RUNS[name]
            drm = name == 'drm page'
            del pages.paths[:], helium_services.paths[:]
            set_locale(REGIONAL_LOCALE if local_state in (SHUT_IN, None) else '')
            net_log, connections = run(name, local_state, mark, earlier, url, steps)
            failures += check(name, net_log, connections, local_state is FINISHED, drm, lists)
            if local_state is SHUT_IN and lists == 'anywhere' and REGIONAL_HOST not in net_log:
                print(f'  FAIL uBlock Origin never fetched its Polish list ({REGIONAL_HOST})')
                failures.append(f'{name}: no Polish list')
            if AD_SECONDS in steps:
                failures += check_ad(name, pages.paths)
            if lists == 'server':
                failures += check_server(name, helium_services.paths)
            if local_state is SHUT_IN_WITH_SERVER:
                failures += check_server_unused(name, helium_services.paths)
            if drm:
                print(f'drm page: the page reported {pages.results}')
                if 'license request' not in pages.results:
                    failures.append('drm page: no license request: MediaDrm not provisioned')
    finally:
        mark_connections(uid, None)
        set_locale('')
        wipe()
        # As root, tar restores the files' owners too.
        shell(f'rm -f {COMMAND_LINE}; tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        label(DATA)
        for server in (pages, helium_services):
            if server:
                server.shutdown()
        for port in (DRM_PORT, SERVER_PORT):
            subprocess.run([ADB, 'reverse', '--remove', f'tcp:{port}'], capture_output=True)
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
