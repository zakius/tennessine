#!/usr/bin/env python3
"""End-to-end test of Settings > Privacy and security > Hardening (dubna's
hardening opt-ins, src/chrome/browser/hardening/android), on the emulator or a
rooted device, with the browser installed there. From a fresh profile with only
memory tagging's pref on, as a device with MTE could have it:

  Memory tagging: this x86_64 device has none, which its switch's description
  says, and the switch can't be turned; its pref on, the browser runs as
  without it, as PartitionAlloc doesn't tag memory without MTE.
  The rest off, the default: the Privacy row opens the page; pages see the
  browser as without the opt-ins.
  Every switch turned on in Settings, then Restart now: what each item
  changes, seen from local pages (adb reverse) whose host names the browser
  maps to the host's server (/data/local/tmp/chrome-command-line, which a
  userdebug build reads):
  - site isolation: a frame from another origin of the same site runs in a
    process of its own (an iframe target), although the emulator has too
    little memory for Android's own site isolation;
  - partitioning: a resource cached by a request with credentials is fetched
    again by one without (Chrome already splits the cache and connections by
    top-level site; this adds the split by credentials, the code cache's and
    HTTP sign-ins');
  - attack surface: no PaymentRequest, motion sensors refused, the battery
    (set to half, not charging, through the emulator console) full and
    charging (secure-context APIs, so asked from a *.localhost page); the
    emulator has no WebGPU adapter with or without the item;
  - HTTPS: a subresource from an HSTS-preloaded host (.app) isn't upgraded
    (Certificate Transparency applies to public roots only: no local test);
  - JIT: no WebAssembly, as V8 runs without JIT.
  Every switch off again, then Restart now: as at first.
  seccomp-bpf: a renderer started with --jitless (here from the command line)
  whose V8 turns JIT back on crashes, as it can't make executable memory.

The test saves the profile, the command line and the battery first and puts
them back at the end.

Usage: tools/hardening_test.py [APK]
"""
import argparse
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from screenshots import ADB, DATA, PACKAGE, SETTINGS, Devtools, adb, devtools, finish_setup, shell
from xpi_install_test import shows_text, tap_text, targets, wait_for

BACKUP = '/data/local/tmp/hardening-test-profile.tar'
COMMAND_LINE = '/data/local/tmp/chrome-command-line'
LOCAL_STATE = f'{DATA}/app_chrome/Local State'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
PRIVACY_SETTINGS = 'org.chromium.chrome.browser.privacy.settings.PrivacySettings'
INTRO = 'Each of these makes attacks on the browser harder'
TITLES = ['Isolate every site', 'Keep network data apart per site',
          'Turn off rarely used web features', 'Stricter HTTPS', 'Run JavaScript without JIT',
          'Memory tagging in every process']
# The switches the test turns, and their Local State prefs (JIT's is a site setting).
PREFS = ['site_isolation', 'partitioning', 'attack_surface', 'https', None]
NO_MTE = 'This device has none, so this does nothing here.'
RESTART = 'Restart now'
# What the renderer's crash leaves in logcat (cr_seccomp), before the syscall's number.
CRASH = 'seccomp-bpf failure'
# A motion sensor's first reading, or the name of the error that stops it.
SENSOR = ("new Promise(r => { const s = new Accelerometer(); s.onerror = e => r(e.error.name);"
          " s.onreading = () => r('reading'); s.start(); })")

OFF = {'origin isolated': False, 'fetched per credentials': 1, 'payments': True,
       'sensors': 'reading', 'webgpu adapter': False, 'battery': [0.5, False],
       'hsts subresource': 0, 'wasm': True}
ON = {'origin isolated': True, 'fetched per credentials': 2, 'payments': False,
      'sensors': 'NotAllowedError', 'webgpu adapter': False, 'battery': [1, True],
      'hsts subresource': 1, 'wasm': False}


class Server:
    """The pages, on the host: each path the browser asked for, in `requests`."""

    def __init__(self):
        self.requests = []
        requests = self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                requests.append(path)
                self.send_response(200)
                if path == '/cached.txt':
                    self.send_header('Cache-Control', 'max-age=3600')
                self.send_header('Content-Type', 'text/html')
                body = b'<!doctype html><title>page</title>'
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, host, path='/page.html'):
        return f'http://{host}:{self.port}{path}'


def evaluate(session, expression):
    result = session.call('Runtime.evaluate', expression=expression, returnByValue=True,
                          awaitPromise=True)
    return result['result'].get('value')


def read_json(path):
    text = shell(f"cat '{path}' 2>/dev/null || true")
    return json.loads(text) if text.strip() else {}


def saved(check, what):
    """Waits until the browser saved what CHECK looks for: it writes its files up to 10 s
    later."""
    try:
        return bool(wait_for(check, 30, what))
    except AssertionError:
        return False


def switches_saved(on):
    hardening = read_json(LOCAL_STATE).get('hardening', {})
    optimizer = (read_json(PREFERENCES).get('profile', {})
                 .get('default_content_setting_values', {}).get('javascript_optimizer'))
    return (all(hardening.get(pref, False) is on for pref in PREFS if pref)
            and (optimizer == 2) is on)


def memory_tagging():
    return read_json(LOCAL_STATE).get('hardening', {}).get('memory_tagging', False)


def pid():
    return shell(f'pidof {PACKAGE} || true').strip()


def open_page(url):
    """Opens URL in a new tab; returns a DevTools session with it, once it loaded."""
    shell(f"am start -a android.intent.action.VIEW -d '{url}' {PACKAGE}")
    target = wait_for(lambda: next((t for t in targets()
                                    if t['type'] == 'page' and t['url'] == url), None), 30, url)
    session = Devtools(target['webSocketDebuggerUrl'])

    # The target lists the URL while the tab still shows its initial about:blank.
    def loaded():
        try:
            return evaluate(session, '[location.href, document.readyState]') == [url, 'complete']
        except SystemExit:  # Devtools.call's exit on an error: a document that went away
            return False
    wait_for(loaded, 30, url)
    return session, target['id']


def close(session, target_id):
    session.close()
    browser = devtools()
    browser.call('Target.closeTarget', targetId=target_id)
    browser.close()


def observe(server, n):
    """What pages see, from hosts no page used before (round N): a new renderer for each
    site, and new cache entries."""
    server.requests.clear()
    seen = {}
    top, top_id = open_page(server.url(f'a{n}.hardening-test.com'))
    frame = server.url(f'b{n}.hardening-test.com')
    evaluate(top, "new Promise(r => document.body.appendChild(Object.assign("
                  f"document.createElement('iframe'), {{src: {json.dumps(frame)}, onload: r}})))")
    browser = devtools()
    found = browser.call('Target.getTargets')['targetInfos']
    browser.close()
    seen['origin isolated'] = any(t['type'] == 'iframe' and t['url'] == frame for t in found)
    seen['wasm'] = evaluate(top, "typeof WebAssembly === 'object'")
    close(top, top_id)

    secure, secure_id = open_page(server.url(f's{n}.localhost'))
    seen['payments'] = evaluate(secure, "typeof PaymentRequest === 'function'")
    seen['sensors'] = evaluate(secure, SENSOR)
    seen['webgpu adapter'] = evaluate(
        secure, 'navigator.gpu ? navigator.gpu.requestAdapter().then(a => a !== null) : false')
    seen['battery'] = evaluate(secure, 'navigator.getBattery().then(b => [b.level, b.charging])')
    # The same resource, with credentials and without.
    for credentials in ('include', 'omit'):
        evaluate(secure, f"fetch('/cached.txt?{n}', {{credentials: '{credentials}'}})"
                         ".then(r => r.text())")
    seen['fetched per credentials'] = server.requests.count('/cached.txt')
    close(secure, secure_id)

    # Upgraded, it's a TLS handshake the plain server never answers.
    page, page_id = open_page(server.url('127.0.0.1', f'/page.html?hsts{n}'))
    evaluate(page, f"fetch({json.dumps(server.url('hsts.app', '/probe'))}, {{mode: 'no-cors'}})"
                   ".catch(() => {})")
    seen['hsts subresource'] = server.requests.count('/probe')
    close(page, page_id)
    return seen


def scroll_until(found, what):
    """Scrolls the settings list down a third of the screen at a time until FOUND()."""
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())

    def scrolled():
        if found():
            return True
        shell(f'input swipe {width // 2} {height * 2 // 3} {width // 2} {height // 3} 1000')
        return False
    return wait_for(scrolled, 60, what)


def open_hardening():
    """Settings > Privacy and security > Hardening, as a user goes there."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {PRIVACY_SETTINGS}')
    scroll_until(lambda: tap_text('Hardening'), 'the Hardening row')
    wait_for(lambda: shows_text(INTRO), 10, 'the Hardening page')
    time.sleep(1)  # the page's animation, which a tap would land in


def enabled(text):
    """Whether the view showing TEXT can be used; None if none shows it."""
    shell('uiautomator dump /sdcard/ui.xml')
    for node in re.findall(r'<node [^>]*>', shell('cat /sdcard/ui.xml')):
        if f' text="{text}"' in node:
            return ' enabled="true"' in node
    return None


def page_end():
    """The page's end: whether memory tagging's switch (whose description says this device
    has none) can be turned, and whether Restart now shows below it."""
    open_hardening()
    scroll_until(lambda: shows_text(NO_MTE), 'the memory tagging switch')
    end = {'memory tagging can be turned': enabled(TITLES[-1])}
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
    shell(f'input swipe {width // 2} {height * 2 // 3} {width // 2} {height // 3} 1000')
    end['restart pending'] = shows_text(RESTART)
    shell('input keyevent KEYCODE_BACK')
    return end


def flip_every_switch(on):
    open_hardening()
    for title in TITLES[:-1]:
        scroll_until(lambda: tap_text(re.escape(title)), title)
        time.sleep(1)
    if not saved(lambda: switches_saved(on), 'the switches'):
        raise AssertionError(f'the switches did not save {"on" if on else "off"}')
    old = pid()
    scroll_until(lambda: tap_text(RESTART), RESTART)
    wait_for(lambda: pid() and pid() != old, 60, 'the browser to restart')
    wait_for(lambda: targets(), 60, 'DevTools after the restart')


def check(failures, what, actual, expected):
    print(f'  {"ok  " if actual == expected else "FAIL"} {what}'
          + ('' if actual == expected else f': {actual!r}, expected {expected!r}'), flush=True)
    if actual != expected:
        failures.append(what)


def run(server, failures):
    print('off, the default, but memory tagging', flush=True)
    end = {'memory tagging can be turned': False, 'restart pending': False}
    check(failures, 'the page', page_end(), end)
    check(failures, 'pages, off', observe(server, 1), OFF)

    print('every switch on, after Restart now', flush=True)
    flip_every_switch(True)
    check(failures, 'pages, on', observe(server, 2), ON)
    check(failures, 'the page after it', page_end(), end)

    print('every switch off again, after Restart now', flush=True)
    flip_every_switch(False)
    check(failures, 'pages, off again', observe(server, 3), OFF)
    check(failures, "memory tagging's pref still on", memory_tagging(), True)


def battery():
    """The emulator's AC and capacity, from dumpsys."""
    text = shell('dumpsys battery')
    return (re.search(r'AC powered: (\w+)', text)[1] == 'true',
            int(re.search(r'level: (\d+)', text)[1]))


def turn_on_memory_tagging():
    """Memory tagging's pref on in the fresh profile's Local State, before its first start."""
    state = read_json(LOCAL_STATE)
    state['hardening'] = {'memory_tagging': True}
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'Local State').write_text(json.dumps(state))
        adb('push', str(Path(tmp, 'Local State')), LOCAL_STATE)
    uid = shell(f'stat -c %u {DATA}').strip()
    shell(f"chmod 600 '{LOCAL_STATE}'; chown {uid}:{uid} '{LOCAL_STATE}';"
          f" chcon \"$(stat -c %C {DATA})\" '{LOCAL_STATE}'")


def write_command_line(flags):
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'command-line').write_text(f'_ {flags}\n')
        adb('push', str(Path(tmp, 'command-line')), COMMAND_LINE)
    shell(f'chmod 644 {COMMAND_LINE}')


def dynamic_code(failures):
    """A renderer started with --jitless whose V8 then reads --no-jitless: seccomp-bpf's
    rule crashes it on V8's first executable memory."""
    print('seccomp-bpf, with --js-flags=--jitless,--no-jitless', flush=True)
    shell(f'am force-stop {PACKAGE}')
    write_command_line('--js-flags=--jitless,--no-jitless')
    adb('logcat', '-c')
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    check(failures, 'the renderer crashes', saved(
        lambda: CRASH in adb('logcat', '-d').decode(errors='replace'), 'the crash'), True)


def set_battery(ac, capacity):
    adb('emu', 'power', 'ac', 'on' if ac else 'off')
    adb('emu', 'power', 'capacity', str(capacity))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    adb('root')
    # adbd restarts as root; wait-for-device waits for this device, not any other.
    adb('wait-for-device', timeout=60)
    if shell(f'ls {BACKUP} 2>/dev/null || true').strip():
        sys.exit(f'{BACKUP}: an earlier run stopped before putting the profile back')
    shell(f'am force-stop {PACKAGE}')
    shell(f'tar -C {DATA} -cf {BACKUP} .')
    command_line = shell(f"cat {COMMAND_LINE} 2>/dev/null || true")
    was = battery()
    server = Server()
    adb('reverse', f'tcp:{server.port}', f'tcp:{server.port}')
    failures = []
    try:
        set_battery(False, 50)
        # One site, hardening-test.com, with two origins; and an HSTS-preloaded host.
        rules = (f'MAP *.hardening-test.com 127.0.0.1:{server.port},'
                 f'MAP hsts.app 127.0.0.1:{server.port}')
        # Without HTTPS upgrades: a navigation to http://a1.hardening-test.com would try
        # https first, and the plain server may never answer that handshake.
        write_command_line(f'--host-resolver-rules="{rules}" --disable-features=HttpsUpgrades')
        shell(f'find {DATA} -mindepth 1 -delete')
        finish_setup()
        turn_on_memory_tagging()
        shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
        wait_for(lambda: targets(), 60, 'DevTools')
        run(server, failures)
        dynamic_code(failures)
    except AssertionError as error:
        failures.append(str(error))
        print(f'FAIL: {error}', flush=True)
    finally:
        shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete')
        shell(f'tar -C {DATA} -xpf {BACKUP}; rm -f {BACKUP}')
        shell(f'chcon -R "$(stat -c %C {DATA})" {DATA}')
        if command_line.strip():
            with tempfile.TemporaryDirectory() as tmp:
                Path(tmp, 'command-line').write_text(command_line)
                adb('push', str(Path(tmp, 'command-line')), COMMAND_LINE)
            shell(f'chmod 644 {COMMAND_LINE}')
        else:
            shell(f'rm -f {COMMAND_LINE}')
        set_battery(*was)
        subprocess.run([ADB, 'reverse', '--remove', f'tcp:{server.port}'], capture_output=True)
        server.httpd.shutdown()
    print(f'failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
