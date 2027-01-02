#!/usr/bin/env python3
"""End-to-end test of Settings > Site settings > Autoplay (dubna's Autoplay
setting, dubna/docs/autoplay.md), on the emulator or a rooted device, with the
browser installed there. Local pages, reached through `adb reverse`, try to
start a video with sound, and a muted one, by themselves:

  Block audio and video, the default: neither plays; Site settings shows the
  choice. A tap in the page plays the video.
  Block audio: the muted video plays, the other doesn't.
  Allow audio and video: the video with sound plays.
  An exception added on the Autoplay page, with Block audio and video: the
  video with sound plays on that site, not on another.

The test chooses in Settings, as a user does, and puts the profile's
Preferences back at the end. ffmpeg makes the video.

Usage: tools/autoplay_test.py [APK]
"""
import argparse
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from screenshots import DATA, PACKAGE, SETTINGS, Devtools, adb, shell
from xpi_install_test import serve, shows_text, tap_text, targets, wait_for

SITE_SETTINGS = 'org.chromium.components.browser_ui.site_settings.SiteSettings'
PREFERENCES = f'{DATA}/app_chrome/Default/Preferences'
BACKUP = '/data/local/tmp/autoplay-test-preferences'
ALLOW, BLOCK_AUDIO, BLOCK = 'Allow audio and video', 'Block audio', 'Block audio and video'
PAGE = ('<!doctype html><meta name="viewport" content="width=device-width">'
        '<video src="video.webm" playsinline {attributes}></video>'
        '<button style="position:fixed;inset:0;opacity:.5"'
        ' onclick="document.querySelector(\'video\').play()">Play</button>')


def write_video(folder):
    """FOLDER/video.webm: two minutes of a test picture with a tone."""
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y',
                    '-f', 'lavfi', '-i', 'testsrc=size=320x240:rate=15:duration=120',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=120',
                    '-c:v', 'libvpx', '-b:v', '100k', '-c:a', 'libopus', '-b:a', '32k',
                    str(Path(folder, 'video.webm'))], check=True)


def write_pages(folder):
    write_video(folder)
    Path(folder, 'sound.html').write_text(PAGE.format(attributes='autoplay'))
    Path(folder, 'muted.html').write_text(PAGE.format(attributes='autoplay muted'))
    Path(folder, 'tap.html').write_text(PAGE.format(attributes=''))


def evaluate(session, expression):
    result = session.call('Runtime.evaluate', expression=expression, returnByValue=True)
    return result['result'].get('value')


def open_page(url):
    """Opens URL in a new tab, once its video can play; returns a DevTools session with it."""
    # A query of its own, as an earlier tab may have the URL.
    url = f'{url}?{time.monotonic_ns()}'
    shell(f'am start -a android.intent.action.VIEW -d {url} {PACKAGE}')
    target = wait_for(lambda: next((t for t in targets()
                                    if t['type'] == 'page' and t['url'] == url), None),
                      30, url)
    session = Devtools(target['webSocketDebuggerUrl'])
    # The target lists the URL while the tab still shows its initial about:blank.
    wait_for(lambda: evaluate(session, 'document.querySelector("video")?.readyState') or 0,
             30, f'the video of {url}')
    return session


def plays(url, tap=False):
    """Whether the video of URL plays, by itself or after a TAP in the page."""
    session = open_page(url)
    try:
        if tap:
            time.sleep(1)  # the page's first paint
            width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())
            shell(f'input tap {width // 2} {height // 2}')
        time.sleep(3)
        return evaluate(session, '(v => !v.paused && v.currentTime > 0)'
                                 '(document.querySelector("video"))')
    finally:
        evaluate(session, 'document.querySelector("video").pause()')
        session.close()


def scroll_until(found, what):
    """Scrolls the settings list down a third of the screen at a time, slowly enough not to
    fling past a row, until FOUND() is true; raises after a minute and wait_for's allowance."""
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())

    def scrolled():
        if found():
            return True
        shell(f'input swipe {width // 2} {height * 2 // 3} {width // 2} {height // 3} 1000')
        return False
    wait_for(scrolled, 60, what)


def tap_in_middle(text):
    """Taps the row with TEXT if it shows away from the screen's edges, where a tap may miss."""
    height = int(re.search(r'x(\d+)', shell('wm size'))[1])
    shell('uiautomator dump /sdcard/ui.xml')
    xml = shell('cat /sdcard/ui.xml')
    match = re.search(rf' text="{re.escape(text)}"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',
                      xml)
    if not match:
        return False
    x1, y1, x2, y2 = map(int, match.groups())
    if not height // 6 < (y1 + y2) // 2 < height * 5 // 6:
        return False
    shell(f'input tap {(x1 + x2) // 2} {(y1 + y2) // 2}')
    return True


def scroll_to(text):
    """Taps TEXT in the settings list, scrolling down to it."""
    scroll_until(lambda: tap_in_middle(text), f'"{text}" in Settings')


def open_autoplay_page():
    """Site settings, then its Autoplay page."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {SITE_SETTINGS}')
    scroll_to('Autoplay')
    wait_for(lambda: shows_text('Sites can start playing audio and video'), 10,
             'the Autoplay page')
    time.sleep(1)  # the page's animation, which a tap would land in


def checked(choice):
    """Whether the radio button of CHOICE is checked: the RadioButton before its text."""
    shell('uiautomator dump /sdcard/ui.xml')
    nodes = re.findall(r'<node [^>]*>', shell('cat /sdcard/ui.xml'))
    texts = [i for i, node in enumerate(nodes) if f' text="{choice}"' in node]
    radios = [i for i, node in enumerate(nodes[:texts[0]] if texts else [])
              if 'class="android.widget.RadioButton"' in node]
    return bool(radios) and 'checked="true"' in nodes[radios[-1]]


def choose(choice):
    open_autoplay_page()
    wait_for(lambda: tap_text(re.escape(choice)) and checked(choice), 10, f'"{choice}"')
    close_settings()


def close_settings():
    for _ in range(2):
        shell('input keyevent KEYCODE_BACK')
        time.sleep(1)


def add_exception(site):
    open_autoplay_page()
    scroll_to('Add site exception')
    wait_for(lambda: shows_text('Add a site'), 10, 'the dialog')
    shell(f'input text {site}')
    time.sleep(1)
    wait_for(lambda: tap_text('Add'), 10, 'Add')
    wait_for(lambda: not shows_text('Add a site') and shows_text(site), 10,
             f'{site} in the list')
    close_settings()


def summary_shows(choice):
    """Whether Site settings shows CHOICE, which only Autoplay's summary says."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {SITE_SETTINGS}')
    try:
        scroll_until(lambda: shows_text(choice), f'"{choice}" in Site settings')
        return True
    except AssertionError:
        return False
    finally:
        shell('input keyevent KEYCODE_BACK')


def check(name, actual, expected, failures):
    print(f'{name} {"pass" if actual == expected else "FAIL"}')
    if actual != expected:
        failures.append(name)


def run(origin, other_origin, failures):
    check('default: sound', plays(f'{origin}/sound.html'), False, failures)
    check('default: muted', plays(f'{origin}/muted.html'), False, failures)
    check('default: summary', summary_shows(BLOCK), True, failures)
    check('default: tap plays', plays(f'{origin}/tap.html', tap=True), True, failures)
    choose(BLOCK_AUDIO)
    check('Block audio: muted', plays(f'{origin}/muted.html'), True, failures)
    check('Block audio: sound', plays(f'{origin}/sound.html'), False, failures)
    choose(ALLOW)
    check('Allow: sound', plays(f'{origin}/sound.html'), True, failures)
    choose(BLOCK)
    # A host: the dialog takes no port.
    add_exception('127.0.0.1')
    check('exception: its site', plays(f'{origin}/sound.html'), True, failures)
    check('exception: another site', plays(f'{other_origin}/sound.html'), False, failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    adb('root')
    adb('wait-for-device', timeout=30)
    shell(f'am force-stop {PACKAGE}')
    # A browser never started has no Preferences yet.
    shell(f"cp '{PREFERENCES}' {BACKUP} || rm -f {BACKUP}")
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        write_pages(tmp)
        server = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        try:
            # 127.0.0.1 and localhost are different sites, both through adb reverse; run()
            # adds an exception for the first.
            run(f'http://127.0.0.1:{port}', f'http://localhost:{port}', failures)
        except AssertionError as error:
            failures.append(str(error))
            print(f'FAIL: {error}')
        finally:
            shell(f'am force-stop {PACKAGE}')
            uid = shell(f'stat -c %u {DATA}').strip()
            shell(f"if [ -e {BACKUP} ]; then cp {BACKUP} '{PREFERENCES}'"
                  f" && chown {uid}:{uid} '{PREFERENCES}' && restorecon '{PREFERENCES}'"
                  f" && rm {BACKUP};"
                  f" else rm -f '{PREFERENCES}'; fi")
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print('failed: ' + ', '.join(failures) if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
