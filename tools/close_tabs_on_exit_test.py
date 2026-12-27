#!/usr/bin/env python3
"""End-to-end test of Settings > Privacy and security > Close tabs on exit
(src/chrome/browser/clear_on_exit), on the emulator or a rooted device, with
the browser installed there. Each case opens two local test pages, ends the
browser one way, starts it again from the launcher and looks for the last page
among its tabs:

  Switch off, Exit: Exit in the app menu keeps the tabs.
  Exit: with the switch on, Exit in the app menu closes them.
  Recents, shown: removing the window's task from Recents while it shows, as
  a swipe from the app to Recents and away does, closes them. Android may keep
  the process, and the window's finishing marks the quit, or end it once the
  window is gone, "remove task"; the test says which.
  Recents, stopped: removing the task after Home closes them. Android ends the
  process, "remove task", and the next one reads that as it starts.
  Recents, then no window: as above, then the browser runs with no window and
  Android ends it in the background: that end doesn't hide the quit, and the
  tabs close.
  Crash: a crash of the browser process in the background keeps them.
  Killed: Android ending the process in the background keeps them.
  Force stop: a force stop closes them.
  Update: an update of the app, after Home or while the window shows, keeps
  them. Android 12 and 13 record it as a force stop.
  Update, then force stop: a force stop after an update, with no window
  opened since, keeps them: the update had ended the window's process.
  Update, reopen, force stop: a force stop of a window opened after the
  update closes them.
  Two windows: the tabs are all windows' tabs. With two windows in Recents
  after Android ended the browser, a swipe of the one reopened, while it
  shows, is a quit; a new window opening while the other is still in Recents
  keeps them.

The test removes a task as Recents does when the user swipes it away
(`am stack remove`, ActivityTaskManager.removeTask), and turns the switch on
and off in Settings; it leaves it off. An update installs the installed APK
again (`adb install -r`), which Android takes for an update. When the tabs
close, the saved tabs of all windows lose the test pages too.

Usage: tools/close_tabs_on_exit_test.py [APK]
"""
import argparse
import re
import sys
import tempfile
import time
from pathlib import Path

from screenshots import DATA, PACKAGE, SETTINGS, adb, shell, tap
from xpi_install_test import SLOW_START, serve, tap_text, targets, wait_for

PRIVACY_SETTINGS = 'org.chromium.chrome.browser.privacy.settings.PrivacySettings'
SWITCH = 'Close tabs on exit'
PREFS = f'{DATA}/shared_prefs/{PACKAGE}_preferences.xml'
# A copy of the installed APK, which an update installs again.
INSTALLED_APK = None


def pid():
    return shell(f'pidof {PACKAGE} || true').strip()


def switch_on():
    return '<boolean name="tennessine.clear_on_exit.close_tabs" value="true" />' in shell(
        f'cat {PREFS}')


def set_switch(on):
    """Turns the switch ON or off in Settings."""
    if switch_on() == on:
        return
    shell(f'am start -n {PACKAGE}/{SETTINGS} --es show_fragment {PRIVACY_SETTINGS}')
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())

    def tapped():
        if tap_text(SWITCH):
            return True
        shell(f'input swipe {width // 2} {height * 2 // 3} {width // 2} {height // 3} 1000')
        return False
    wait_for(tapped, 30, f'"{SWITCH}" in Settings')
    wait_for(lambda: switch_on() == on, 10, 'the switch to change')
    shell('input keyevent KEYCODE_BACK')


def page_targets(origin):
    return [t for t in targets() if t['type'] == 'page' and t['url'].startswith(origin)]


def launch():
    """Starts the browser from the launcher and waits for its tabs."""
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    wait_for(lambda: any(t['type'] == 'page' for t in targets()), 60, 'a tab')
    time.sleep(3)  # restoring the tabs


def open_pages(one_url, two_url):
    """Opens both test pages, each in a tab, and saves the tabs (Home)."""
    for url, title in ((one_url, 'one'), (two_url, 'two')):
        shell(f"am start -a android.intent.action.VIEW -d '{url}' {PACKAGE}")
        # DevTools lists the URL before the navigation commits (still about:blank);
        # waiting for the page's title ensures a committed entry for TabPersistentStore.
        wait_for(lambda: any(t['url'] == url and t.get('title') == title
                             for t in page_targets(url)),
                 30, url)
    shell('input keyevent KEYCODE_HOME')
    wait_for(lambda: saved(one_url) and saved(two_url), 30, 'the tabs to be saved')
    time.sleep(3)  # let tab_state0 metadata finish writing


def restores_last_page(two_url, kept):
    """Whether the last test page comes back as a tab, as KEPT says it should. Its tab is the one
    shown, which the browser loads as it restores the tabs; the test waits twenty seconds for it,
    and longer for a slow start when it should come back."""
    try:
        wait_for(lambda: any(t['url'] == two_url for t in page_targets(two_url)), 20, two_url,
                 slow_start=SLOW_START if kept else 0)
        return True
    except AssertionError:
        return False


def task_id():
    """The browser's latest task in Recents (dumpsys lists hidden ones before)."""
    recents = shell('dumpsys activity recents')
    # Android 12 and 13 list more after the package.
    return re.search(rf'Recent #\d+: Task{{\w+ #(\d+) type=\w+ A=\d+:{re.escape(PACKAGE)}[ }}]',
                     recents)[1]


def exit_from_menu():
    width, height = map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups())

    def tapped():
        if tap_text('Exit'):
            return True
        # A busy browser can take the swipe for a tap, which closes the menu: then it opens again.
        if not tap(resource_id='menu_button'):
            shell(f'input swipe {width // 2} {height * 2 // 3} {width // 2} {height // 3} 1000')
        return False
    wait_for(tapped, 30, 'Exit in the menu')


def end_by_exit():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    wait_for(shown, 30, 'the window to show')
    time.sleep(1)
    exit_from_menu()
    wait_for(lambda: not pid(), 30, 'the browser to quit')


def shown():
    """Whether the browser's window is the one shown, resumed."""
    # Android 12 lists mResumedActivity, 16 topResumedActivity.
    return PACKAGE in shell('dumpsys activity activities | grep ResumedActivity || true')


def end_by_removal_shown():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    # Removed before it shows, the window counts as stopped, and Android ends the process.
    wait_for(shown, 30, 'the window to show')
    time.sleep(1)
    shell(f'am stack remove {task_id()}')
    time.sleep(3)
    print(f'  Recents, shown: Android {"kept" if pid() else "ended"} the process')


def forget_quit_mark():
    """Drops the quit a window marks as it finishes, which may come before Android ends the
    process, so that only Android's record of the end tells."""
    tmp = '/data/local/tmp/close-tabs-test-prefs.xml'
    # Written into the same file, which keeps its owner and SELinux label.
    shell(f'grep -v quit_requested {PREFS} > {tmp}; cat {tmp} > {PREFS}; rm {tmp}')


def end_by_removal_stopped():
    shell(f'am stack remove {task_id()}')
    wait_for(lambda: not pid(), 30, 'Android to end the process')
    forget_quit_mark()


def end_by_removal_then_no_window():
    end_by_removal_stopped()
    # A query to one of its content providers starts the browser with no window.
    shell(f'content query --uri content://{PACKAGE}.FileProvider/none || true')
    wait_for(pid, 30, 'the browser to start')
    end_by_kill()


def end_by_crash():
    shell(f'kill -SEGV {pid()}')
    wait_for(lambda: not pid(), 30, 'the crash')


def end_by_kill():
    shell(f'kill -KILL {pid()}')
    wait_for(lambda: not pid(), 30, 'the kill')


def end_by_force_stop():
    shell(f'am force-stop {PACKAGE}')


def update():
    adb('install', '-r', INSTALLED_APK)


def end_by_update_shown():
    shell(f'monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1')
    wait_for(shown, 30, 'the window to show')
    update()


def end_by_update_then_force_stop():
    update()
    # The force stop ends a process with no window, as a content provider's query starts.
    shell(f'content query --uri content://{PACKAGE}.FileProvider/none || true')
    wait_for(pid, 30, 'the browser to start')
    end_by_force_stop()


def end_by_update_reopen_force_stop():
    update()
    launch()
    shell('input keyevent KEYCODE_HOME')
    time.sleep(3)
    end_by_force_stop()


def new_window(url):
    """Opens URL in a new window, a task of its own, as Chromium's "New window" does."""
    shell(f'am start -n {PACKAGE}/org.chromium.chrome.browser.ChromeTabbedActivity'
          f' -f 0x18000000 --ez com.android.chrome.prefer_new true'
          f' --es com.android.browser.application_id {PACKAGE} --ez create_new_tab true'
          f" -a android.intent.action.VIEW -d '{url}'")


def saved(url):
    """Whether the browser's saved tabs, all windows', have URL."""
    return url in shell(f'cat {DATA}/app_tabs/0/* 2>/dev/null | strings || true')


def two_windows(origin):
    one_url = f'{origin}/one.html?case=tw'
    two_url = f'{origin}/two.html?case=tw'
    new_url = f'{origin}/two.html?new=tw'
    shell(f'am force-stop {PACKAGE}')
    launch()
    set_switch(True)
    shell(f"am start -a android.intent.action.VIEW -d '{one_url}' {PACKAGE}")
    wait_for(lambda: any(t['url'] == one_url and t.get('title') == 'one'
                         for t in page_targets(one_url)),
             30, 'one.html')
    new_window(two_url)
    wait_for(lambda: any(t['url'] == two_url and t.get('title') == 'two'
                         for t in page_targets(two_url)),
             30, 'two.html')
    shell('input keyevent KEYCODE_HOME')
    wait_for(lambda: saved(one_url) and saved(two_url), 30, 'the tabs to be saved')
    time.sleep(3)
    end_by_kill()
    launch()
    wait_for(lambda: any(t['url'] == two_url for t in page_targets(two_url)),
             30, 'the window with two.html')
    shell(f'am stack remove {task_id()}')
    time.sleep(3)
    # Not one.html, which the check below looks for.
    new_window(new_url)
    wait_for(lambda: any(t['url'] == new_url for t in page_targets(new_url)),
             30, 'the new window')
    time.sleep(3)
    if not saved(one_url):
        raise AssertionError('the tabs were closed')


CASES = [
    ('switch off, Exit', False, end_by_exit, True),
    ('Exit', True, end_by_exit, False),
    ('Recents, shown', True, end_by_removal_shown, False),
    ('Recents, stopped', True, end_by_removal_stopped, False),
    ('Recents, then no window', True, end_by_removal_then_no_window, False),
    ('crash', True, end_by_crash, True),
    ('killed', True, end_by_kill, True),
    ('force stop', True, end_by_force_stop, False),
    ('update', True, update, True),
    ('update, shown', True, end_by_update_shown, True),
    ('update, then force stop', True, end_by_update_then_force_stop, True),
    ('update, reopen, force stop', True, end_by_update_reopen_force_stop, False),
]


def run(origin, case_id, switch, end, kept):
    one_url = f'{origin}/one.html?case={case_id}'
    two_url = f'{origin}/two.html?case={case_id}'
    shell(f'am force-stop {PACKAGE}')
    launch()
    set_switch(switch)
    open_pages(one_url, two_url)
    end()
    launch()
    found = restores_last_page(two_url, kept)
    if found != kept:
        raise AssertionError(f'the tabs were {"kept" if found else "closed"}')
    if not kept and saved(one_url):
        raise AssertionError('the saved tabs still have one.html')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    adb('root')
    adb('wait-for-device', timeout=30)
    failures = 0
    global INSTALLED_APK
    with tempfile.TemporaryDirectory() as tmp:
        INSTALLED_APK = f'{tmp}/installed.apk'
        installed = shell(f'pm path {PACKAGE}').strip().removeprefix('package:')
        adb('pull', installed, INSTALLED_APK)
        for page in ('one', 'two'):
            Path(tmp, f'{page}.html').write_text(f'<!doctype html><title>{page}</title>{page}')
        server = serve(tmp)
        port = server.server_address[1]
        adb('reverse', f'tcp:{port}', f'tcp:{port}')
        origin = f'http://127.0.0.1:{port}'
        try:
            for index, (name, switch, end, kept) in enumerate(CASES, 1):
                try:
                    run(origin, f'c{index:02d}', switch, end, kept)
                    print(f'{name} pass')
                except AssertionError as error:
                    failures += 1
                    print(f'{name} FAIL: {error}')
            try:
                two_windows(origin)
                print('two windows pass')
            except AssertionError as error:
                failures += 1
                print(f'two windows FAIL: {error}')
        finally:
            shell(f'am force-stop {PACKAGE}')
            launch()
            set_switch(False)
            shell(f'am force-stop {PACKAGE}')
            adb('reverse', '--remove', f'tcp:{port}')
            server.shutdown()
    print(f'{len(CASES) + 1 - failures} of {len(CASES) + 1} passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
