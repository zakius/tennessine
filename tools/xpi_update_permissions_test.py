#!/usr/bin/env python3
"""End-to-end test of a Firefox add-on's update that needs more permissions, on
Android (zakius/dubna#456), on the emulator or an attached device, with the
browser installed there.

A local HTTPS server stands in for addons.mozilla.org (AMO), as in
xpi_android_listing_test.py, and serves the add-on's versions, signed by a test
root that the browser trusts (xpi_install_test.py). Version 1.0 installs from
its page. Version 2.0 also needs `tabs`: it doesn't install, 1.0 stays on, a
message says that the update needs new permissions, and so does the add-on's
entry on chrome://extensions. A restart within a day shows no message by
itself; the Update button there does. The message's button opens the
permissions prompt: Back leaves the update waiting, and Deny ends it. Version
3.0 asks again, and Allow installs it with `tabs`. The test removes the add-on
and the command line at the end. With APK, it first installs that build over the
installed one (an x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/xpi_update_permissions_test.py [APK]
"""
import argparse
import sys
import tempfile
import time
from pathlib import Path

import amo_user_agent_test
import xpi_android_listing_test
from amo_user_agent_test import AMO, COMMAND_LINE, certificate
from screenshots import PACKAGE, Devtools, adb, shell
from ublock_test import entry, evaluate, extensions_page
from xpi_android_listing_test import ANDROID, FakeAmo
from xpi_install_test import (DEVICE_ROOT, background, clear_downloads, extension_id, shows_text,
                              signing_root, tap_link, tap_text, targets, uninstall, wait_for, write_page,
                              xpi)

GECKO_ID = 'xpi-update-permissions@tennessine.test'
ADDON_ID = extension_id(GECKO_ID)
# dubna's oganesson_firefox_add_ons_strings.grdp, and Chromium's prompt.
MESSAGE = 'needs new permissions to update'
PROMPT = 'Read your browsing history'  # The warning for tabs on Android.


def publish(root, version, *permissions):
    """AMO's current version of the add-on is VERSION from now on."""
    name = f'update-{version}.xpi'
    Path(FakeAmo.folder, name).write_bytes(
        xpi(root, gecko_id=GECKO_ID, version=version, permissions=permissions))
    xpi_android_listing_test.ANSWERS[GECKO_ID] = 200, {'current_version': {
        'version': version, 'compatibility': ANDROID, 'file': {'url': f'https://{AMO}/{name}'}}}


def has_tabs():
    """Asks the add-on, so it also has to run."""
    return evaluate(wait_for(lambda: background(ADDON_ID), 30, 'the add-on to run'),
                    "browser.permissions.contains({permissions: ['tabs']})")


def info():
    """The add-on, as chrome://extensions gets it."""
    return evaluate(extensions_page(), f'chrome.developerPrivate.getExtensionInfo("{ADDON_ID}")')


def version():
    return info()['version']


def update():
    """The Update button on chrome://extensions, until the check ends."""
    evaluate(extensions_page(), 'chrome.developerPrivate.autoUpdate()')


def waits():
    """Whether chrome://extensions says that an update waits for the user."""
    add_on = info()
    assert add_on['state'] == 'ENABLED', f'the add-on is {add_on["state"]}'
    return any('needs new permissions' in warning for warning in add_on['runtimeWarnings'])


def open_prompt():
    wait_for(lambda: tap_text('Review'), 30, "the message's button")
    wait_for(lambda: shows_text(PROMPT), 30, 'the permissions prompt')
    time.sleep(1)  # the prompt ignores taps for a moment after it opens


def run_waits(root):
    publish(root, '2.0', 'tabs')
    update()
    wait_for(lambda: shows_text(MESSAGE), 30, 'the message')
    assert waits(), "chrome://extensions doesn't say that the update waits"
    assert version() == '1.0', f'version {version()} runs before an answer'
    assert not has_tabs(), 'tabs came without an answer'


def run_restart():
    # A force-stop drops unsaved preferences, including the installation.
    wait_for(lambda: (entry(ADDON_ID) or {}).get("firefox_offered_update", {}).get("version") == "2.0",
             30, "the browser to save the offer")
    # Leave chrome://extensions before the restart. DevTools lists restored
    # tabs before they have a renderer to answer Runtime.evaluate.
    page = extensions_page()
    session = Devtools(page['webSocketDebuggerUrl'])
    try:
        session.call('Page.navigate', url=f'https://{AMO}/install.html')
    finally:
        session.close()
    wait_for(lambda: any(t['id'] == page['id'] and t['url'].startswith('https://')
                         for t in targets()), 30, 'the install page')
    shell(f'am force-stop {PACKAGE}')
    FakeAmo.requests.clear()
    shell(f'am start -a android.intent.action.VIEW -d https://{AMO}/install.html {PACKAGE}')
    wait_for(lambda: any(asked == GECKO_ID for asked, _ in FakeAmo.requests), 60,
             "the start's check")
    time.sleep(10)
    assert not shows_text(MESSAGE), 'the message came again on the same day'
    assert version() == '1.0', f'version {version()} runs after a restart'


def run_closed():
    update()
    open_prompt()
    shell('input keyevent KEYCODE_BACK')
    wait_for(lambda: not shows_text(PROMPT), 30, 'the prompt to close')
    assert waits(), 'Back refused the update'
    assert version() == '1.0', f'version {version()} runs after Back'


def run_denied():
    update()
    open_prompt()
    wait_for(lambda: tap_text('Deny'), 30, 'Deny')
    wait_for(lambda: not waits(), 30, 'the update to be refused')
    assert version() == '1.0', f'version {version()} runs after Deny'
    assert not has_tabs(), 'Deny granted tabs'


def run_allowed(root):
    publish(root, '3.0', 'tabs')
    update()
    open_prompt()
    wait_for(lambda: tap_text('Allow'), 30, 'Allow')
    wait_for(lambda: version() == '3.0', 60, 'version 3.0')
    assert has_tabs(), 'no tabs after Allow'
    assert not waits(), 'the update still waits'


def install(root):
    uninstall(ADDON_ID)
    publish(root, '1.0')
    tap_link(f'https://{AMO}/install.html')
    wait_for(lambda: tap_text('Add extension'), 30, 'the install prompt')
    wait_for(lambda: tap_text('Got it'), 30, 'the post-install dialog')
    assert version() == '1.0', f'version {version()} installed'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    # The keys in a folder of their own, which the server doesn't serve.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as keys:
        root = signing_root(keys)
        spki = certificate(Path(keys))
        FakeAmo.folder = tmp
        Path(tmp, 'install.xpi').write_bytes(xpi(root, gecko_id=GECKO_ID))
        write_page(tmp, 'install.xpi')
        server = amo_user_agent_test.serve(Path(keys), FakeAmo)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        adb('push', str(root), DEVICE_ROOT)
        Path(keys, 'command-line').write_text(
            f'_ --host-resolver-rules="MAP {AMO} 127.0.0.1:{port}"'
            f' --ignore-certificate-errors-spki-list={spki}'
            f' --firefox-add-ons-signature-root={DEVICE_ROOT}\n')
        adb('push', str(Path(keys, 'command-line')), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE} {DEVICE_ROOT}')
        # Its next start reads the command line.
        shell(f'am force-stop {PACKAGE}')
        clear_downloads(['install'])
        # Each step starts where the one before ended, so the first failure
        # ends the test.
        try:
            for name, step, step_args in (
                    ('version 1.0 installs', install, (root,)),
                    ('an update that needs more waits', run_waits, (root,)),
                    ('no second message on the same day', run_restart, ()),
                    ('Back is no answer', run_closed, ()),
                    ('Deny keeps the old version', run_denied, ()),
                    ('Allow installs the next one', run_allowed, (root,))):
                try:
                    step(*step_args)
                except AssertionError as error:
                    print(f'{name} FAIL: {error}')
                    sys.exit(1)
                print(f'{name} pass', flush=True)
            uninstall(ADDON_ID)
        finally:
            shell(f'rm -f {COMMAND_LINE} {DEVICE_ROOT}')
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()


if __name__ == '__main__':
    main()
