#!/usr/bin/env python3
"""End-to-end test of what the browser downloads by itself (Settings > Privacy
and security > Browser traffic), on the emulator or a rooted device, with the
browser installed there. It needs the internet.

Two runs, each on a fresh profile, each with a net log (--log-net-log) and
about two and a half minutes long: the new tab page, then example.com. The
second run starts with Browser traffic set to Shut in.

  Defaults (Direct): the hosts must be the page, the search engine, and what
  the rows download directly: uBlock Origin from GitHub (tried again 30 s
  later if it fails) and its filter lists, component updates (certificates),
  Chrome Web Store update checks, and MediaDrm provisioning.
  Shut in: only the page and the search engine.

Both runs must get an answer from the page, and the defaults run from GitHub
for uBlock Origin and from the component update server for the certificates:
without them the run proves nothing, or the certificates row never checks. An
answer is any HTTP response; the test doesn't read it.
Hosts under qjz9zk, which domain substitution leaves and the browser blocks,
are listed apart. The net logs stay in work/traffic-test/.

The net log sees only Chromium's network stack: Java's own fetchers (the
variations seed, Omaha, the connectivity check) rely on domain substitution
alone, and the first-run flow, which starts the seed fetch, is skipped.

The test saves the profile first and puts it back at the end, and removes
the command line. With APK, it first installs
that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/traffic_test.py [APK]
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from screenshots import DATA, PACKAGE, UBLOCK, adb, shell
from xpi_install_test import wait_for

# The browser reads it on a userdebug build (AndroidInfo.isDebugAndroid());
# SELinux keeps apps out of /data/local itself.
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
NET_LOG = f'{DATA}/cache/net.json'
BACKUP = '/data/local/tmp/traffic-test-profile.tar'
KEEP = Path(__file__).resolve().parent.parent / 'work/traffic-test'
PAGE = 'example.com'
# Long enough for the component updater's first check, MediaDrm's
# pre-provisioning (1 min after startup) and uBO's retry.
RUN_SECONDS = 150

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
    ('www.googleapis.com', '/certificateprovisioning/'): 'MediaDrm provisioning',
}
DIRECT_SUFFIXES = {'.gvt1.com': 'component downloads'}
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


def why_allowed(host, paths, defaults):
    if host == PAGE:
        return 'the page'
    if host in SEARCH_ENGINE:
        return 'the search engine'
    if not defaults:
        return None
    if host in DIRECT:
        return DIRECT[host]
    for suffix, what in DIRECT_SUFFIXES.items():
        if host.endswith(suffix):
            return what
    for key, what in DIRECT.items():
        if isinstance(key, tuple) and key[0] == host and all(
                not p or p.startswith(key[1]) for p in paths):
            return what
    return None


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


def run(name, local_state):
    """A fresh profile, with LOCAL_STATE written before its first start, and
    the browser open for RUN_SECONDS; returns the net log's text."""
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
    shell(f'echo "_ --disable-fre --no-default-browser-check --no-first-run'
          f' --log-net-log={NET_LOG} --net-log-capture-mode=Default" > {COMMAND_LINE};'
          f' chmod 644 {COMMAND_LINE}')
    print(f'{name}: {RUN_SECONDS} s', flush=True)
    # The new tab page first: a fresh profile opens it from the launcher.
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    time.sleep(15)
    shell(f'am start -a android.intent.action.VIEW -d https://{PAGE}/ {PACKAGE}')
    time.sleep(RUN_SECONDS - 15)
    shell(f'am force-stop {PACKAGE}')
    shell(f'rm -f {COMMAND_LINE}')
    path = KEEP / f'{name.replace(" ", "-")}.json'
    adb('pull', NET_LOG, str(path))
    return path.read_text(errors='replace')


def check(name, net_log, defaults):
    """Prints the run's hosts; returns its failures."""
    seen, ublock, answered = hosts_of(net_log)
    failures = []
    for host in sorted(seen):
        if host.endswith('.qjz9zk'):
            continue
        what = why_allowed(host, seen[host], defaults)
        paths = ', '.join(sorted(p for p in seen[host] if p)[:3])
        print(f'  {"ok  " if what else "FAIL"} {host} ({what or "not allowed"}) {paths}')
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
    expected = [PAGE] + (['github.com', 'update.googleapis.com'] if defaults else [])
    for host in expected:
        if host not in answered:
            print(f'  FAIL {host} never answered a request')
            failures.append(f'{name}: no answer from {host}')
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
    try:
        for name, local_state in (('defaults', None), ('shut in', SHUT_IN)):
            failures += check(name, run(name, local_state), local_state is None)
    finally:
        wipe()
        # As root, tar restores the files' owners too.
        shell(f'rm -f {COMMAND_LINE}; tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        label(DATA)
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
