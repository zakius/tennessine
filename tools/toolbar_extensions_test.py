#!/usr/bin/env python3
"""End-to-end test that pinned extensions leave the location bar room on a
phone's toolbar (zakius/tennessine#71, PhoneExtensionsWidth.java), on the
emulator or a rooted device, with the browser installed there.

Five test extensions with a toolbar button load with --load-extension, in
developer mode, which unpacked extensions need, and are pinned. In portrait and
in landscape, the location bar must keep at least 120dp, or a quarter of the
screen's width where that is wider, and the extensions menu button must show.
Portrait must show fewer than all five of their buttons, and landscape, being
wider, at least one and as many as portrait. It puts developer mode and the
rotation back, removes the command line and the extensions at the end. With APK, it first installs that build
over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/toolbar_extensions_test.py [APK]
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from extensions_test import (COMMAND_LINE, developer_mode, extension_key, extensions_page,
                             restart, write_extension)
from screenshots import PACKAGE, adb, shell
from xpi_install_test import wait_for

EXTENSIONS = '/data/local/tmp/toolbar-extensions-test'
COUNT = 5
NAME = 'Toolbar test'
MIN_LOCATION_BAR_DP = 120


def toolbar_extensions(folder):
    """COUNT extensions with a toolbar button in FOLDER; returns their IDs."""
    ids = []
    for number in range(COUNT):
        key, extension_id = extension_key(folder, f'toolbar{number}')
        write_extension(folder / f'toolbar{number}', {
            'manifest.json': json.dumps({
                'manifest_version': 3, 'name': f'{NAME} {number}', 'version': '1.0',
                'key': key, 'action': {'default_title': f'{NAME} {number}'},
            }),
        })
        ids.append(extension_id)
    return ids


def nodes():
    """The views on screen: (resource ID, text and description, bounds)."""
    shell('uiautomator dump /sdcard/ui.xml')
    xml = shell('cat /sdcard/ui.xml')
    found = []
    for node in re.finditer(r'<node [^>]*>', xml):
        attributes = dict(re.findall(r' ([\w-]+)="([^"]*)"', node.group()))
        bounds = tuple(map(int, re.findall(r'\d+', attributes.get('bounds', ''))))
        found.append((attributes.get('resource-id', ''),
                      attributes.get('text', '') + ' ' + attributes.get('content-desc', ''),
                      bounds))
    return found


def check_toolbar(orientation):
    """Checks the toolbar in ORIENTATION; returns how many extensions' buttons
    it shows."""
    shell(f'settings put system user_rotation {orientation}')
    time.sleep(5)  # the rotation and the layout after it
    density = int(re.search(r'(\d+)\s*$', shell('wm density').strip()).group(1)) / 160
    views = nodes()
    location = next((b for i, _, b in views if i.endswith(':id/location_bar')), None)
    assert location, 'no location bar on screen'
    screen_width = max(b[2] for _, _, b in views if len(b) == 4)
    width = location[2] - location[0]
    least = max(MIN_LOCATION_BAR_DP * density, screen_width / 4) - 2 * density
    assert width >= least, (f'the location bar is {width / density:.0f}dp wide,'
                            f' less than {least / density:.0f}dp')
    assert any(i.endswith(':id/extensions_menu_button') for i, _, _ in views), \
        'no extensions menu button'
    return sum(1 for _, text, _ in views if NAME in text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    wait_for(lambda: b'\tdevice' in adb('devices'), 30, 'adb as root')
    if args.apk:
        adb('install', '-r', args.apk)
    rotation = shell('settings get system accelerometer_rotation').strip()
    user_rotation = shell('settings get system user_rotation').strip()
    if user_rotation == 'null':
        user_rotation = '0'
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ids = toolbar_extensions(tmp)
        shell(f'rm -rf {EXTENSIONS}; mkdir -p {EXTENSIONS}')
        for number in range(COUNT):
            adb('push', str(tmp / f'toolbar{number}'), f'{EXTENSIONS}/toolbar{number}')
        folders = ','.join(f'{EXTENSIONS}/toolbar{number}' for number in range(COUNT))
        (tmp / 'command-line').write_text(f'_ --load-extension={folders}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSIONS}')
        restart()
        was_developer_mode = developer_mode(True)
        try:
            restart()
            for extension_id in ids:
                extensions_page(
                    'new Promise(done => chrome.developerPrivate.updateExtensionConfiguration('
                    f"{{extensionId: '{extension_id}', pinnedToToolbar: true}}, done))")
            shell('settings put system accelerometer_rotation 0')
            shown = {}
            for name, orientation in (('portrait', 0), ('landscape', 1)):
                try:
                    shown[name] = check_toolbar(orientation)
                    print(f'pass: {name}, {shown[name]} of {COUNT} buttons shown')
                except AssertionError as error:
                    failures.append(name)
                    print(f'FAIL: {name}: {error}')
            if shown.get('portrait') == COUNT:
                failures.append('portrait')
                print(f'FAIL: portrait shows all {COUNT} buttons, so nothing was fitted')
            landscape = shown.get('landscape')
            if landscape is not None and (landscape < 1 or landscape < shown.get('portrait', 0)):
                failures.append('landscape')
                print(f'FAIL: landscape shows {shown["landscape"]} buttons,'
                      f' portrait {shown.get("portrait")}')
        finally:
            shell(f'settings put system user_rotation {user_rotation}')
            shell(f'settings put system accelerometer_rotation {rotation}')
            developer_mode(was_developer_mode)
            shell(f'rm -rf {COMMAND_LINE} {EXTENSIONS}')
            shell(f'am force-stop {PACKAGE}')
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
