#!/usr/bin/env python3
"""End-to-end test of what the browser downloads by itself (Settings > Privacy
and security > Browser traffic), on the emulator or a rooted device, with the
browser installed there. It needs the internet.

Three runs, each on a fresh profile, each with a net log (--log-net-log) and
about two and a half minutes long: the new tab page, then example.com. The
second run starts with Browser traffic set to Shut in. The third, on the
defaults again, opens a page that plays protected media instead.

  Defaults (Direct): the hosts must be the page, the search engine, and what
  the rows download directly: uBlock Origin from GitHub (tried again 30 s
  later if it fails) and its filter lists, component updates (certificates),
  and Chrome Web Store update checks. No Widevine: MediaDrm provisions only
  once a page asks for DRM.
  Shut in: only the page and the search engine.
  DRM page: what the defaults allow, and MediaDrm provisioning, which the
  page's request for Widevine starts. A local page, reached through
  `adb reverse`, makes a Widevine session and a license request; it must get
  that far, in the same page, with no reload.

Every run must get an answer from the page, and the defaults runs from GitHub
for uBlock Origin and from the component update server for the certificates:
without them the run proves nothing, or the certificates row never checks. An
answer is any HTTP response; the test doesn't read it.
Hosts under qjz9zk, which domain substitution leaves and the browser blocks,
are listed apart. The net logs and the connections stay in work/traffic-test/.

The net log sees only Chromium's network stack. So that Java's own fetchers
(the variations seed, Omaha, the connectivity check) are seen too, every
connection the browser's uid opens is tagged with a connmark bit and read from
the kernel's connection tracking table during the run: each must be a socket
the net log shows (by its local address and port), a connect attempt it logs
that failed (IPv6 racing IPv4, which logs no local address), or a DNS query,
which the system sends for the browser. What the browser connects to in the
last 15 seconds of a run, while its net log reaches the file, isn't checked.
tennessine has no first-run flow, so each run starts the browser as its first
start does, with no flags but the net log's.

The test saves the profile first and puts it back at the end, and removes
the command line. With APK, it first installs
that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/traffic_test.py [APK]
"""
import argparse
from collections import Counter
import http.server
import ipaddress
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import urllib.parse
from urllib.parse import urlsplit

from screenshots import ADB, DATA, PACKAGE, UBLOCK, adb, shell
from xpi_install_test import wait_for

# The browser reads it on a userdebug build (AndroidInfo.isDebugAndroid());
# SELinux keeps apps out of /data/local itself.
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
NET_LOG = f'{DATA}/cache/net.json'
BACKUP = '/data/local/tmp/traffic-test-profile.tar'
KEEP = Path(__file__).resolve().parent.parent / 'work/traffic-test'
PAGE = 'example.com'
# Long enough for the component updater's first check, MediaDrm's
# pre-provisioning (1 min after startup, if a page ever asked) and uBO's retry.
RUN_SECONDS = 150
# The connmark bit of the browser's connections. Android saves its socket
# marks in the low 20 bits only. The kernel keeps a closed TCP connection at
# least 10 s and an unanswered UDP one 30 s, so a read every POLL_SECONDS
# sees them all but one refused at once by a reset, which carried no data.
CONNMARK = 0x10000000
POLL_SECONDS = 3
DNS_PORTS = {53, 853}
# The browser writes its net log to the file some seconds after the events:
# it stays open this long after the last checked read of its connections, so
# the log has them all. What it connects to meanwhile isn't checked.
FLUSH_SECONDS = 15

SEARCH_ENGINE = {'duckduckgo.com'}
# What the rows of the Direct preset download, by host, or by host and path.
DIRECT = {
    'github.com': 'uBlock Origin',
    'objects.githubusercontent.com': 'uBlock Origin',
    'release-assets.githubusercontent.com': 'uBlock Origin',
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
# Browser traffic's Shut in preset in Local State (components/browser_traffic):
# every row downloads on request (1), and the server is checked on request (1).
SHUT_IN = {'browser_traffic': {
    **{row: {'download': 1} for row in ('certificates', 'drm', 'extensions', 'content_blocker')},
    'health_check': 1,
    'chosen': True,
}}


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
    if host in (PAGE, 'localhost'):
        return 'the page'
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


def mark_connections(uid, on):
    """Starts or stops tagging the connections of UID with CONNMARK."""
    for iptables in ('iptables', 'ip6tables'):
        rule = (f'-t mangle {{}} OUTPUT -m owner --uid-owner {uid}'
                f' -j CONNMARK --set-xmark {CONNMARK:#x}/{CONNMARK:#x}')
        # A run stopped by a kill leaves its rule: one is enough, and none stays.
        if on:
            shell(f'{iptables} {rule.format("-C")} 2>/dev/null'
                  f' || {iptables} {rule.format("-I")}')
        else:
            shell(f'while {iptables} {rule.format("-D")} 2>/dev/null; do :; done')


def tagged_connections():
    """The tagged connections in the kernel's connection tracking table, as
    {(protocol, source, source port, destination, destination port)}, by
    their original direction, which comes first on each line."""
    found = set()
    for line in shell('cat /proc/net/nf_conntrack').splitlines():
        mark = re.search(r' mark=(\d+)', line)
        ports = re.search(r' sport=(\d+) dport=(\d+)', line)
        if not mark or not int(mark[1]) & CONNMARK or not ports:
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


def serve_drm_page():
    """The DRM run's page on DRM_PORT; the server's `results` lists what the
    page reported, in order."""
    results = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path, _, query = self.path.partition('?')
            if path == '/result':
                results.append(urllib.parse.unquote(query))
            self.send_response(200 if path in ('/drm.html', '/result') else 404)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            if path == '/drm.html':
                self.wfile.write(DRM_PAGE)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', DRM_PORT), Handler)
    server.results = results
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run(name, local_state, earlier, url):
    """A fresh profile, with LOCAL_STATE written before its first start, and
    the browser open for RUN_SECONDS, opening URL after 15 s; returns the net
    log's text and the browser's connections. EARLIER has the connections
    already seen, which the kernel still lists for a while; this run's are
    added to it."""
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
    earlier |= tagged_connections()
    # Each connection, with the seconds into the run when it was first seen.
    connections = {}
    start = time.time()
    # The new tab page first: a fresh profile opens it from the launcher.
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    page_opened = False
    while time.time() < start + RUN_SECONDS:
        time.sleep(POLL_SECONDS)
        for connection in tagged_connections() - earlier:
            connections.setdefault(connection, round(time.time() - start))
        if not page_opened and time.time() >= start + 15:
            shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')
            page_opened = True
    flushed = time.time() + FLUSH_SECONDS
    while time.time() < flushed:
        time.sleep(POLL_SECONDS)
        earlier |= tagged_connections()
    shell(f'am force-stop {PACKAGE}')
    earlier |= tagged_connections() | set(connections)
    shell(f'rm -f {COMMAND_LINE}')
    path = KEEP / f'{name.replace(" ", "-")}.json'
    adb('pull', NET_LOG, str(path))
    path.with_suffix('.connections.json').write_text(
        json.dumps(sorted([*connection, seconds] for connection, seconds in connections.items())))
    return path.read_text(errors='replace'), connections


def check(name, net_log, connections, defaults, drm):
    """Prints the run's hosts and connections; returns its failures."""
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
        print(f'  {"ok  " if defaults else "FAIL"} {host} (uBlock Origin\'s filter lists)')
        if not defaults:
            failures.append(f'{name}: {host}, from uBlock Origin')
    blocked = sorted(h for h in seen if h.endswith('.qjz9zk'))
    if blocked:
        print(f'  blocked in the browser: {", ".join(blocked)}')
    # Without these the run proves nothing (the device was offline, the log
    # was cut short, or the browser never got going), or the certificates row
    # never checks.
    expected = (['localhost', WIDEVINE[0]] if drm else [PAGE]) + (
        ['github.com', 'update.googleapis.com'] if defaults else [])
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    wait_for(lambda: b'\tdevice' in adb('devices'), 30, 'adb as root')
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
    server = None
    runs = (('defaults', None, f'https://{PAGE}/'),
            ('shut in', SHUT_IN, f'https://{PAGE}/'),
            ('drm page', None, f'http://localhost:{DRM_PORT}/drm.html'))
    try:
        server = serve_drm_page()
        adb('reverse', f'tcp:{DRM_PORT}', f'tcp:{DRM_PORT}')
        mark_connections(uid, True)
        for name, local_state, url in runs:
            drm = name == 'drm page'
            net_log, connections = run(name, local_state, earlier, url)
            failures += check(name, net_log, connections, local_state is None, drm)
        print(f'drm page: the page reported {server.results}')
        if 'license request' not in server.results:
            failures.append('drm page: no license request: MediaDrm not provisioned')
    finally:
        mark_connections(uid, False)
        wipe()
        # As root, tar restores the files' owners too.
        shell(f'rm -f {COMMAND_LINE}; tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        label(DATA)
        if server:
            server.shutdown()
        subprocess.run([ADB, 'reverse', '--remove', f'tcp:{DRM_PORT}'], capture_output=True)
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
