#!/usr/bin/env python3
"""End-to-end test of the home page that Firefox add-ons read
(zakius/tennessine#44), on the emulator or a rooted device, with the browser
installed there.

A test add-on loads with --load-extension, with developer mode on, which
unpacked add-ons need. The test sets a home page in Settings > Homepage: the
add-on's browserSettings.homepageOverride.get() must give it, and onChange must
have fired with it. Then the new tab page, which Firefox names about:newtab.
The home page stays the new tab page, which is the default. The test puts
developer mode back, and removes the command line and the add-on at the end.
With APK, it first installs that build over the installed one (an x86_64 build
for the emulator: ./tennessine.py build x64).

Usage: tools/home_page_test.py [APK]
"""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from extensions_test import COMMAND_LINE, backgrounds, developer_mode, evaluate, restart
from screenshots import PACKAGE, SETTINGS, adb, shell, tap
from xpi_install_test import extension_id, wait_for

GECKO_ID = 'home-page@tennessine.test'
ADD_ON = '/data/local/tmp/home-page-test'
HOMEPAGE_SETTINGS = 'org.chromium.chrome.browser.homepage.settings.HomepageSettings'
HOME = 'https://home-page.test/start'
NEW_TAB = 'about:newtab'

MANIFEST = {
    'manifest_version': 2, 'name': 'Home page test', 'version': '1.0',
    'browser_specific_settings': {'gecko': {'id': GECKO_ID}},
    'permissions': ['browserSettings'],
    'background': {'scripts': ['background.js']},
}
BACKGROUND = '''
window.changes = [];
browser.browserSettings.homepageOverride.onChange.addListener(
    details => window.changes.push(details.value));
'''


def in_add_on(expression):
    target = wait_for(lambda: next(iter(backgrounds(extension_id(GECKO_ID))), None), 30,
                      'the test add-on')
    return evaluate(target, expression)


def home_page():
    return in_add_on('browser.browserSettings.homepageOverride.get({})'
                     '.then(details => details.value, error => String(error))')


def in_settings(choose):
    """Runs CHOOSE in Settings > Homepage, then leaves it."""
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {HOMEPAGE_SETTINGS}')
    time.sleep(2)  # the page's animation, which a tap would land in
    choose()
    shell('input keyevent KEYCODE_BACK')
    time.sleep(1)


def type_home_page():
    wait_for(lambda: tap(resource_id='edit_text'), 30, 'the home page field')
    time.sleep(1)
    # An earlier run's page stays in the field.
    shell('input keyevent KEYCODE_MOVE_END ' + 'KEYCODE_DEL ' * (len(HOME) + 5))
    shell(f"input text '{HOME}'")
    time.sleep(1)
    shell('input keyevent KEYCODE_BACK')  # the keyboard
    time.sleep(1)


def choose_new_tab_page():
    wait_for(lambda: tap(resource_id='radio_button_chrome_ntp'), 30, 'the new tab page option')
    time.sleep(1)


def check(choose, expected):
    in_settings(choose)
    wait_for(lambda: home_page() == expected, 10, f'homepageOverride.get() to give {expected}',
             slow_start=0)


def run():
    check(choose_new_tab_page, NEW_TAB)
    in_add_on('window.changes = []')
    for choose, expected in ((type_home_page, HOME), (choose_new_tab_page, NEW_TAB)):
        check(choose, expected)
        # Each key typed in the field is a change of its own.
        wait_for(lambda: in_add_on('window.changes.at(-1)') == expected, 10,
                 f'onChange with {expected}', slow_start=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp, 'add-on')
        folder.mkdir()
        (folder / 'manifest.json').write_text(json.dumps(MANIFEST))
        (folder / 'background.js').write_text(BACKGROUND)
        shell(f'rm -rf {ADD_ON}')
        adb('push', str(folder), ADD_ON)
        command_line = Path(tmp, 'command-line')
        command_line.write_text(f'_ --load-extension={ADD_ON}\n')
        adb('push', str(command_line), COMMAND_LINE)
    shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {ADD_ON}')
    restart()
    was_developer_mode = developer_mode(True)
    failure = None
    try:
        restart()
        run()
    except AssertionError as error:
        failure = error
    finally:
        developer_mode(was_developer_mode)
        shell(f'rm -rf {COMMAND_LINE} {ADD_ON}')
        shell(f'am force-stop {PACKAGE}')
    print(f'FAIL: {failure}' if failure else 'all passed')
    sys.exit(1 if failure else 0)


if __name__ == '__main__':
    main()
