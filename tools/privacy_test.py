#!/usr/bin/env python3
"""End-to-end test of the privacy defaults that break nothing (#71), on the
emulator or a rooted device, with the browser installed there. Each part
starts from a fresh profile with setup finished.

  Accept-Language and navigator.languages name only the first of the user's
  languages (dubna/patches/accept-language.patch): with the browser in
  Polish, then English (Android's per-app languages), the header of a page and
  its image is pl-PL with its base language, as Chromium's reduction sends it,
  and no English.
  A referrer to another origin is trimmed to its origin, whatever the page's
  referrer policy (dubna/patches/referrer-trim.patch): a page that asks for
  unsafe-url, for an image, an image redirected to another origin, and a link
  it follows. The same origin still gets the whole address.
  WebRTC: by default two peer connections in a page connect, and the page sees
  its host candidates as .local names, not the local address. With the privacy
  opt-in that hides it, the page gets no host candidate.
  Global Privacy Control: by default no request has Sec-GPC and there
  is no navigator.globalPrivacyControl. With the opt-in, a page, its image
  and a worker's request send Sec-GPC: 1, and the page and the worker see true.
  Its switch in Settings > Privacy and security turns it on.
  What #71 asks that Helium's and Inox's patches already have is off in a
  fresh profile: metrics, network prediction, hyperlink auditing, Safe
  Browsing and its extended reporting, and the privacy sandbox's ad APIs.
  Pages still have speech recognition, which Helium hides for want of a
  backend on the desktop (patches/tennessine/helium-speech-recognition-android.patch).
  (tennessine's crash log uploads nothing.)

Two local servers, on two ports of the device that adb reverse takes to the
host, are the two sites. The test saves the profile first and puts it back at
the end.

Usage: tools/privacy_test.py
"""
import http.server
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from hardening_test import PRIVACY_SETTINGS, scroll_until
from screenshots import ADB, DATA, PACKAGE, SETTINGS, Devtools, adb, finish_setup, shell
from ublock_test import evaluate
from xpi_install_test import tap_text, targets, wait_for

BACKUP = '/data/local/tmp/privacy-test-profile.tar'
# The two sites' ports on the device.
SITE_PORT, OTHER_PORT = 8131, 8132
SITE = f'http://localhost:{SITE_PORT}'
OTHER = f'http://localhost:{OTHER_PORT}'
PAGE = f'''<!doctype html><meta name="viewport" content="width=device-width">
<meta name="referrer" content="unsafe-url"><title>page</title>
<img src="/same"><img src="{OTHER}/img"><img src="/redirect">
<a href="{OTHER}/next">next</a>'''
# Two peer connections in one page: their candidates, and whether a data
# channel between them opens within 10 s.
PEERS = """(async () => {
  const a = new RTCPeerConnection(), b = new RTCPeerConnection();
  const candidates = [];
  a.onicecandidate = e => { if (e.candidate) { candidates.push([e.candidate.type, e.candidate.address]); b.addIceCandidate(e.candidate); } };
  b.onicecandidate = e => { if (e.candidate) a.addIceCandidate(e.candidate); };
  const channel = a.createDataChannel('x');
  const opened = new Promise(done => channel.onopen = () => done(true));
  await a.setLocalDescription(await a.createOffer());
  await b.setRemoteDescription(a.localDescription);
  await b.setLocalDescription(await b.createAnswer());
  await a.setRemoteDescription(b.localDescription);
  const open = await Promise.race([opened, new Promise(done => setTimeout(() => done(false), 10000))]);
  a.close();
  b.close();
  return {candidates, open};
})()"""

# A worker that asks for a file of the site and says what it sees.
WORKER = """new Promise(done => {
  const worker = new Worker(URL.createObjectURL(new Blob([
    `fetch('ORIGIN/worker-fetch').then(() => postMessage(navigator.globalPrivacyControl))`])));
  worker.onmessage = e => done(e.data);
})""".replace('ORIGIN', SITE)


def serve(routes):
    """A server on the host for ROUTES, {path: (status, headers, body)}; its
    `headers` has each path's last request headers."""
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split('?')[0]
            seen[path] = dict(self.headers)
            status, headers, body = routes.get(path, (404, {}, b''))
            self.send_response(status)
            for name, value in {**headers, 'Content-Length': str(len(body))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.headers = seen
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def fresh(preferences=None):
    """A fresh profile with setup finished and PREFERENCES, then the browser
    on SITE's page."""
    shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
    # chrome://local-state is an internal debugging page, off by default.
    finish_setup({'internal_only_uis_enabled': True})
    uid = shell(f'stat -c %u {DATA}').strip()
    path = f'{DATA}/app_chrome/Default/Preferences'
    shell(f'mkdir -p -m 771 {DATA}/app_chrome/Default')
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'Preferences').write_text(json.dumps(preferences or {}))
        adb('push', str(Path(tmp, 'Preferences')), path)
    shell(f"chmod 600 '{path}'; chown -R {uid}:{uid} {DATA}/app_chrome;"
          f' chcon -R "$(stat -c %C {DATA})" {DATA}/app_chrome')
    shell(f"am start -a android.intent.action.VIEW -d '{SITE}/page?secret=1' {PACKAGE}")
    return wait_for(lambda: next((t for t in targets() if t['type'] == 'page'
                                  and t['url'].startswith(f'{SITE}/page')), None),
                    60, 'the page')


def internal_page(url, read):
    """The JSON that the internal page URL shows, which the expression READ
    gives once it has loaded, in the open tab: Android doesn't open chrome://
    URLs from other apps."""
    page = next(t for t in targets() if t['type'] == 'page')
    session = Devtools(page['webSocketDebuggerUrl'])
    try:
        session.call('Page.navigate', url=url)
    finally:
        session.close()
    page = wait_for(lambda: next((t for t in targets() if t['url'].startswith(url)), None),
                    30, url)
    return json.loads(wait_for(lambda: evaluate(page, read), 30, url))


def pref(prefs, name):
    """The value of pref NAME in chrome://prefs-internals' or
    chrome://local-state's JSON."""
    for key in name.split('.'):
        prefs = prefs.get(key, {})
    return prefs.get('value')


def check(failures, what, ok, seen=None):
    print(f'  {"ok  " if ok else "FAIL"} {what}' + ('' if ok or seen is None else f': {seen}'),
          flush=True)
    if not ok:
        failures.append(what)


def defaults(failures, site, other):
    print('defaults', flush=True)
    # The browser's languages follow Android's for it, not its prefs.
    shell(f'cmd locale set-app-locales {PACKAGE} --locales pl-PL,en-US')
    page = fresh()
    wait_for(lambda: '/same' in site.headers and {'/img', '/redirected'} <= other.headers.keys(),
             30, 'the images')
    language = site.headers['/page'].get('Accept-Language')
    check(failures, 'Accept-Language has only the first language',
          language == 'pl-PL,pl;q=0.9', language)
    language = site.headers['/same'].get('Accept-Language')
    check(failures, "so does the page's image's", language == 'pl-PL,pl;q=0.9', language)
    languages = evaluate(page, 'navigator.languages')
    check(failures, 'navigator.languages too', languages == ['pl-PL'], languages)
    # Helium hides it on the desktop, which lacks a backend; Android has the system's recognizer.
    speech = evaluate(page, "['SpeechRecognition', 'webkitSpeechRecognition'].filter(n => n in window)")
    check(failures, 'pages have speech recognition',
          speech == ['SpeechRecognition', 'webkitSpeechRecognition'], speech)
    url = f'{SITE}/page?secret=1'
    origin = f'{SITE}/'
    referrers = {path: site.headers[path].get('Referer') for path in ('/same', '/redirect')}
    check(failures, 'the same origin gets the whole address',
          referrers == {'/same': url, '/redirect': url}, referrers)
    referrer = other.headers['/img'].get('Referer')
    check(failures, "another origin's image gets only the origin", referrer == origin, referrer)
    referrer = other.headers['/redirected'].get('Referer')
    check(failures, 'so does one redirected there', referrer == origin, referrer)
    evaluate(page, 'document.querySelector("a").click()')
    wait_for(lambda: '/next' in other.headers, 30, 'the link')
    referrer = other.headers['/next'].get('Referer')
    check(failures, 'and a link to it', referrer == origin, referrer)
    page = wait_for(lambda: next((t for t in targets() if t['url'] == f'{OTHER}/next'), None),
                    30, 'the next page')
    referrer = evaluate(page, 'document.referrer')
    check(failures, 'document.referrer is the origin too', referrer == origin, referrer)
    result = evaluate(page, PEERS)
    hosts = [address for kind, address in result['candidates'] if kind == 'host']
    check(failures, 'WebRTC: host candidates, as .local names',
          hosts and all(address.endswith('.local') for address in hosts), result)
    check(failures, 'two peer connections connect', result['open'], result)
    prefs = internal_page('chrome://prefs-internals',
                          "document.readyState == 'complete' && document.body?.innerText")
    expected = {
        # NETWORK_PREDICTION_NEVER: no preconnects, prefetches or DNS ahead.
        'net.network_prediction_options': 2,
        'enable_a_ping': False,
        'safebrowsing.enabled': False,
        'safebrowsing.scout_reporting_enabled': False,
        'privacy_sandbox.m1.topics_enabled': False,
        'privacy_sandbox.m1.fledge_enabled': False,
        'privacy_sandbox.m1.ad_measurement_enabled': False,
    }
    seen = {name: pref(prefs, name) for name in expected}
    check(failures, 'no network prediction, link pings, Safe Browsing or ad APIs',
          seen == expected, seen)
    local_state = internal_page(
        'chrome://local-state',
        "(t => t.startsWith('{') && t)(document.getElementById('content')?.textContent.trim() || '')")
    metrics = pref(local_state, 'user_experience_metrics.reporting_enabled')
    check(failures, 'no metrics', metrics is False, metrics)


def global_privacy_control(failures, site):
    print('Global Privacy Control', flush=True)
    shell(f'cmd locale set-app-locales {PACKAGE} --locales en-US')  # for the switch's label
    site.headers.clear()
    page = fresh()
    check_signal(failures, site, page, on=False)
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {PRIVACY_SETTINGS}')
    scroll_until(lambda: tap_text('Tell sites not to sell or share your data'), 'its switch')
    shell('input keyevent KEYCODE_BACK')
    site.headers.clear()
    shell(f"am start -a android.intent.action.VIEW -d '{SITE}/page?switched=1' {PACKAGE}")
    page = wait_for(lambda: next((t for t in targets() if t['url'].endswith('?switched=1')), None),
                    30, 'the page with the switch on')
    check_signal(failures, site, page, on=True)


def check_signal(failures, site, page, on):
    """Whether PAGE's requests and scripts have the Global Privacy Control signal."""
    wait_for(lambda: '/same' in site.headers, 30, 'the image')
    worker = evaluate(page, WORKER)
    headers = {path: site.headers[path].get('Sec-GPC')
               for path in ('/page', '/same', '/worker-fetch')}
    check(failures, 'Sec-GPC: 1 on every request' if on else 'no request has Sec-GPC',
          set(headers.values()) == {'1' if on else None}, headers)
    seen = [evaluate(page, 'navigator.globalPrivacyControl'), worker]
    check(failures, f'navigator.globalPrivacyControl in the page and its worker: {"true" if on else "none"}',
          seen == ([True, True] if on else [None, None]), seen)


def hidden(failures):
    print('WebRTC hides the local address (the opt-in)', flush=True)
    page = fresh({'webrtc': {'ip_handling_policy': 'default_public_interface_only'}})
    result = evaluate(page, PEERS)
    check(failures, 'no host candidate',
          not any(kind == 'host' for kind, _ in result['candidates']), result)


def main():
    adb('root')
    adb('wait-for-device', timeout=30)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back; see'
                 ' traffic_test.py for how to restore it.')
    html = {'Content-Type': 'text/html'}
    png = {'Content-Type': 'image/png'}
    site = serve({'/page': (200, html, PAGE.encode()), '/same': (200, png, b''),
                  '/redirect': (302, {'Location': f'{OTHER}/redirected'}, b''),
                  '/worker-fetch': (200, html, b'')})
    other = serve({'/img': (200, png, b''), '/redirected': (200, png, b''),
                   '/next': (200, html, b'<title>next</title>')})
    for port, server in ((SITE_PORT, site), (OTHER_PORT, other)):
        adb('reverse', f'tcp:{port}', f'tcp:{server.server_address[1]}')
    shell(f'am force-stop {PACKAGE}')
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    failures = []
    try:
        defaults(failures, site, other)
        hidden(failures)
        global_privacy_control(failures, site)
    finally:
        shell(f'cmd locale set-app-locales {PACKAGE}')
        shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
        shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
        for port in (SITE_PORT, OTHER_PORT):
            subprocess.run([ADB, 'reverse', '--remove', f'tcp:{port}'], capture_output=True)
        site.shutdown()
        other.shutdown()
    print(f'{len(failures)} failed' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
