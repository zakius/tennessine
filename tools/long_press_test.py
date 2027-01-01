#!/usr/bin/env python3
"""End-to-end test of the mousedown that a long press gives extensions, and only
them, before the menu opens (zakius/tennessine#153,
dubna/patches/long-press-mousedown.patch), on the emulator or a rooted device,
with the browser installed there.

A test extension's content script and the page itself record the events they
get, the page with listeners for every mouse, pointer, touch, focus and click
event on its window, document and elements, in both phases, in a shadow tree,
in an attribute and with `once`.

  Link: a long press on a link gives the content script one trusted mousedown
  of the right button, where the page's contextmenu event is, and before it.
  The page gets none, also not in performance.eventCounts, in window.event while
  the content script makes its script run, or by losing its `once` listener.
  Cancelled: a content script that cancels and stops the event changes nothing
  for the page, and the menu opens.
  Tap: a tap after that gives both the usual events, once each.
  Frame: in an iframe, only the content script in it gets the mousedown, with
  the frame's coordinates.
  Long animation frame: one that the content script's listener made doesn't tell
  the page that there was an event.
  uBlock Origin: "Block element…" on a link opens the built-in one's picker on
  that link, also after a tap elsewhere.

It puts developer mode back and removes the command line and the extension at
the end. With APK, it first installs that build over the installed one (an
x86_64 build for the emulator: ./tennessine.py build x64).

Usage: tools/long_press_test.py [APK]
"""
import argparse
import http.server
import json
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from extensions_test import (COMMAND_LINE, developer_mode, extension_key, restart,
                             write_extension)
from screenshots import (DEVTOOLS_PORT, PACKAGE, UBLOCK, Devtools, adb, devtools, shell)
from ublock_test import filters
from xpi_install_test import shows_text, tap_text, targets, wait_for, wait_loaded

EXTENSION = '/data/local/tmp/long-press-test'
# The top of the iframe in /framed, in CSS pixels.
FRAME_TOP = 60

CONTENT_SCRIPT = """
var seen = [];        // what this world got, in order
var cancel = false;   // whether to cancel and stop the next mousedown
function record(event) {
  seen.push({type: event.type, trusted: event.isTrusted, button: event.button,
             x: event.clientX, y: event.clientY, target: event.target.id});
}
addEventListener('mousedown', event => {
  record(event);
  // The page's connectedCallback runs inside this listener.
  const probe = document.createElement('x-probe');
  document.documentElement.append(probe);
  probe.remove();
  if (location.pathname === '/slow') {
    document.body.style.background = 'silver';
    const end = performance.now() + 150;
    while (performance.now() < end);
  }
  if (cancel) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}, true);
addEventListener('contextmenu', record, true);
// The rest of the event's way.
var passed = [];
for (const [name, target] of [['window', window], ['document', document]]) {
  for (const capture of [true, false]) {
    target.addEventListener('mousedown', () => passed.push(`${name} ${capture}`), capture);
  }
}
"""

PAGE_SCRIPT = """
var seen = [];     // every event of the page, once per listener
var windowEvent = [];
function record(at) {
  return event => seen.push({at, type: event.type, trusted: event.isTrusted,
                             x: event.clientX, y: event.clientY});
}
customElements.define('x-probe', class extends HTMLElement {
  connectedCallback() { windowEvent.push(String(window.event)); }
});
const link = document.getElementById('link');
const root = document.getElementById('host').attachShadow({mode: 'open'});
root.innerHTML = '<span id="inner" style="display:block;height:100%">link</span>';
const types = ['mousedown', 'mouseup', 'mousemove', 'mouseover', 'mouseout', 'mouseenter',
               'mouseleave', 'click', 'auxclick', 'dblclick', 'contextmenu',
               'pointerdown', 'pointerup', 'pointermove', 'pointercancel', 'pointerover',
               'pointerout', 'pointerenter', 'pointerleave', 'gotpointercapture',
               'lostpointercapture', 'touchstart', 'touchmove', 'touchend', 'touchcancel',
               'focus', 'blur', 'focusin', 'focusout', 'selectstart', 'dragstart'];
for (const [name, target] of Object.entries({window, document, link, root,
                                             inner: root.getElementById('inner')})) {
  for (const type of types) {
    for (const capture of [true, false]) {
      target.addEventListener(type, record(`${name} ${capture}`), {capture, passive: true});
    }
  }
}
link.addEventListener('mousedown', record('once'), {once: true});
link.onclick = event => event.preventDefault();
"""

FILL = 'position:fixed;inset:0'
LINK_PAGE = f"""<a id="link" href="/linked" style="{FILL}" onmousedown="record('attribute')(event)">
<span id="host" style="display:block;height:100%"></span></a><script>{PAGE_SCRIPT}</script>"""
PAGES = {
    '/link': LINK_PAGE,
    # No listeners here: the page has none, and the frame's are its own.
    '/framed': f"""<iframe src="/link" style="position:fixed;left:0;top:{FRAME_TOP}px;border:0;
width:100%;height:calc(100% - {FRAME_TOP}px)"></iframe><script>
var seen = [];
for (const type of ['mousedown', 'mouseup', 'click', 'contextmenu'])
  addEventListener(type, event => seen.push({{type: event.type}}), true);</script>""",
    '/slow': f"""<a href="/linked" style="{FILL}">link</a><script>
var frames = [];
new PerformanceObserver(list => {{
  for (const entry of list.getEntries())
    frames.push({{duration: entry.duration, event: entry.firstUIEventTimestamp,
                 scripts: entry.scripts.map(script => script.invoker)}});
}}).observe({{type: 'long-animation-frame', buffered: true}});</script>""",
    '/block': """<p id="other" style="position:fixed;inset:0 0 70%">text</p>
<a id="blockme" href="/linked" style="position:fixed;inset:30% 0 0">link</a>""",
}


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ('<!doctype html><meta name="viewport" content="width=device-width">'
                f'<title>test</title><body>{PAGES.get(self.path, "linked")}').encode()
        self.send_response(200)
        for name, value in (('Content-Type', 'text/html; charset=utf-8'),
                            ('Content-Length', str(len(body)))):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Tab:
    """A new tab with the page at URL, and the scripts of its frames in the page's
    own world and in extensions'."""

    def __init__(self, url):
        browser = devtools()
        self.id = browser.call('Target.createTarget', url=url)['targetId']
        browser.close()
        target = wait_for(lambda: next((t for t in targets() if t['id'] == self.id), None),
                          30, url)
        self.session = Devtools(target['webSocketDebuggerUrl'])
        wait_loaded(self.session, url)
        # It reports the worlds there are, then each new one.
        self.session.call('Runtime.enable')
        tree = self.session.call('Page.getFrameTree')['frameTree']
        self.top = tree['frame']['id']
        self.child = next((c['frame']['id'] for c in tree.get('childFrames', [])), None)
        time.sleep(2)  # its first paint

    def run(self, expression, extension=None, frame=None):
        """EXPRESSION's value in FRAME (the top one by default), in the page's world
        or EXTENSION's."""
        frame = frame or self.top
        self.session.call('Runtime.evaluate', expression='0')  # takes in new worlds' events
        world = [c['id'] for c in (event['params']['context'] for event in self.session.events
                                   if event['method'] == 'Runtime.executionContextCreated')
                 if c['auxData']['frameId'] == frame
                 and (c['origin'] == f'chrome-extension://{extension}' if extension
                      else c['auxData']['isDefault'])]
        assert world, f'{extension or "the page"} has no world in the frame'
        result = self.session.call('Runtime.evaluate', expression=expression,
                                   contextId=world[-1], returnByValue=True)
        if 'exceptionDetails' in result:
            raise AssertionError(f'{expression}: {result["exceptionDetails"]}')
        return result['result'].get('value')

    def close(self):
        self.session.close()
        browser = devtools()
        browser.call('Target.closeTarget', targetId=self.id)
        browser.close()


def screen():
    return tuple(map(int, re.search(r'(\d+)x(\d+)', shell('wm size')).groups()))


def long_press(before):
    """Long-presses the middle of the screen until the link's menu opens, calling
    BEFORE ahead of each try: a slow emulator can miss one."""
    width, height = screen()
    middle = f'{width // 2} {height // 2}'

    def press():
        before()
        shell(f'input swipe {middle} {middle} 1000')
        # Another press would end up in an open menu, so look twice.
        return shows_text('Copy link address') or shows_text('Copy link address')

    wait_for(press, 30, "the link's menu")


def close_menu():
    shell('input keyevent KEYCODE_BACK')
    wait_for(lambda: not shows_text('Copy link address'), 10, 'the menu to close')


def of_type(events, event_type):
    return [event for event in events if event['type'] == event_type]


def check_page_saw_no_mousedown(events):
    """That EVENTS, the page's after a long press, have its contextmenu event, and
    none of a mouse button; returns the contextmenu event."""
    for event_type in ('mousedown', 'mouseup', 'click', 'auxclick'):
        found = of_type(events, event_type)
        assert not found, f'the page got {event_type}: {found}'
    menus = [event for event in of_type(events, 'contextmenu') if event['at'] == 'window true']
    assert len(menus) == 1, f'the page got {len(menus)} contextmenu events'
    return menus[0]


def check_extension_saw_it(events, menu, target):
    """That EVENTS, the content script's, are one trusted mousedown on TARGET, where
    the page's contextmenu event MENU was, then contextmenu."""
    types = [event['type'] for event in events]
    assert types == ['mousedown', 'contextmenu'], f'the content script got {types}'
    down = events[0]
    assert down['trusted'] and down['button'] == 2 and down['target'] == target, down
    # contextmenu is a PointerEvent, whose coordinates can have a fraction.
    assert abs(down['x'] - menu['x']) <= 1 and abs(down['y'] - menu['y']) <= 1, (down, menu)


def run_link(tab, extension):
    def clear():
        tab.run('seen = []; windowEvent = []')
        tab.run('seen = []; passed = []; cancel = false', extension)

    long_press(clear)
    menu = check_page_saw_no_mousedown(tab.run('seen'))
    # The link's shadow host: the listener is outside the shadow tree.
    check_extension_saw_it(tab.run('seen', extension), menu, 'host')
    passed = tab.run('passed', extension)
    assert passed == ['window true', 'document true', 'document false', 'window false'], passed
    assert tab.run("performance.eventCounts.get('mousedown')") == 0, 'performance.eventCounts'
    window_event = tab.run('windowEvent')
    assert window_event == ['undefined'], f'window.event in the page: {window_event}'
    close_menu()


def run_cancelled(tab, extension):
    def clear():
        tab.run('seen = []')
        tab.run('seen = []; passed = []; cancel = true', extension)

    try:
        long_press(clear)
        menu = check_page_saw_no_mousedown(tab.run('seen'))
        check_extension_saw_it(tab.run('seen', extension), menu, 'host')
        passed = tab.run('passed', extension)
        assert passed == [], f'listeners after the one that stopped it: {passed}'
        close_menu()
    finally:
        tab.run('cancel = false', extension)


def run_tap(tab, extension):
    """After run_link() and run_cancelled(): the page's `once` listener is still there."""
    tab.run('seen = []; windowEvent = []')
    tab.run('seen = []', extension)
    width, height = screen()
    shell(f'input tap {width // 2} {height // 2}')
    wait_for(lambda: of_type(tab.run('seen'), 'click'), 10, 'the click', slow_start=0)
    time.sleep(1)  # anything after it
    events = tab.run('seen')
    for event_type in ('pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click'):
        at = [event['at'] for event in of_type(events, event_type)]
        assert at.count('window true') == 1, f'{event_type} {at.count("window true")} times'
    at = [event['at'] for event in of_type(events, 'mousedown')]
    assert at.count('once') == 1 and at.count('attribute') == 1, at
    assert tab.run("performance.eventCounts.get('mousedown')") == 1, 'performance.eventCounts'
    # What window.event shows the page of an event that it does get.
    assert tab.run('windowEvent') == ['[object MouseEvent]'], tab.run('windowEvent')
    seen = tab.run('seen', extension)
    assert [(e['type'], e['button']) for e in seen] == [('mousedown', 0)], seen


def run_frame(tab, extension, link_y):
    """LINK_Y is where the same press was in /link, without a frame."""
    def clear():
        tab.run('seen = []')
        tab.run('seen = []', extension)
        tab.run('seen = []', frame=tab.child)
        tab.run('seen = []', extension, tab.child)

    long_press(clear)
    menu = check_page_saw_no_mousedown(tab.run('seen', frame=tab.child))
    seen = tab.run('seen', extension, tab.child)
    check_extension_saw_it(seen, menu, 'host')
    y = seen[0]['y']
    assert abs(link_y - y - FRAME_TOP) <= 1, f'{y} in the frame, {link_y} without one'
    for world in (None, extension):
        assert tab.run('seen', world) == [], f'the page around the frame: {tab.run("seen", world)}'
    close_menu()


def run_slow(tab, extension):
    long_press(lambda: tab.run('frames = []'))
    close_menu()

    def slow_frames():
        return [frame for frame in tab.run('frames') if frame['duration'] >= 150]

    frames = wait_for(slow_frames, 10, 'the long animation frame', slow_start=0)
    assert all(frame['event'] == 0 and not frame['scripts'] for frame in frames), frames


def picker():
    """The element picker's frame. /json/list leaves frames out."""
    browser = devtools()
    try:
        return next((t for t in browser.call('Target.getTargets')['targetInfos']
                     if t['type'] == 'iframe' and UBLOCK in t['url']
                     and 'epicker-ui.html' in t['url']), None)
    finally:
        browser.close()


def run_ublock(tab):
    # uBO's content script keeps the place once it has the page's filters.
    wait_for(lambda: tab.run('self.vAPI?.mouseClick instanceof Object', UBLOCK), 30,
             "uBlock Origin's content script")
    width, height = screen()
    # Without the long press's mousedown, uBO would pick what is under this tap. Its
    # place is a little low where the browser has a bar below the page too.
    page_top = tab.run('screen.height - innerHeight') * tab.run('devicePixelRatio')
    shell(f'input tap {width // 2} {int(page_top) + height // 20}')
    wait_for(lambda: tab.run('vAPI.mouseClick.y > 0', UBLOCK), 10, 'the tap', slow_start=0)
    long_press(lambda: None)

    def tap_item():
        if tap_text('Block element.*'):
            return True
        # The item is below the visible part of the open menu.
        shell(f'input swipe {width // 2} {height // 2} {width // 2} {height // 4} 300')
        return False

    wait_for(tap_item, 30, 'Block element…')
    frame = wait_for(picker, 30, "uBlock Origin's picker")
    session = Devtools(f'ws://127.0.0.1:{DEVTOOLS_PORT}/devtools/page/{frame["targetId"]}')

    def candidates():
        """The filters it offers for the element it picked."""
        return session.call('Runtime.evaluate', returnByValue=True, expression="""
            [...document.querySelectorAll('#cosmeticFilters .changeFilter li')]
                .map(item => item.textContent)""")['result'].get('value')

    try:
        offered = wait_for(candidates, 20, 'the picker to pick an element', slow_start=0)
    finally:
        session.close()
    assert any('#blockme' in text for text in offered), f'it picked another element: {offered}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    adb('root')
    adb('wait-for-device', timeout=30)
    if args.apk:
        adb('install', '-r', args.apk)
    failures = []

    def run(name, step, *step_args):
        try:
            step(*step_args)
            print(f'pass: {name}', flush=True)
        except AssertionError as error:
            failures.append(name)
            print(f'FAIL: {name}: {error}', flush=True)
            # A menu left open would take the next step's touches.
            if shows_text('Copy link address'):
                shell('input keyevent KEYCODE_BACK')

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    # uBO trusts localhost itself less than its other names (see ublock_test.py).
    site = f'http://page.localhost:{port}'
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        key, extension = extension_key(tmp, 'extension')
        write_extension(tmp / 'extension', {
            'manifest.json': json.dumps({
                'manifest_version': 3, 'name': 'Long press test', 'version': '1.0', 'key': key,
                'content_scripts': [{'matches': ['http://page.localhost/*'], 'js': ['content.js'],
                                     'all_frames': True, 'run_at': 'document_start'}],
            }),
            'content.js': CONTENT_SCRIPT,
        })
        shell(f'rm -rf {EXTENSION}')
        adb('push', str(tmp / 'extension'), EXTENSION)
        (tmp / 'command-line').write_text(f'_ --load-extension={EXTENSION}\n')
        adb('push', str(tmp / 'command-line'), COMMAND_LINE)
    shell(f'chmod 644 {COMMAND_LINE}; chmod -R a+rX {EXTENSION}')
    adb('reverse', f'tcp:{port}', f'tcp:{port}')
    restart()
    was_developer_mode = developer_mode(True)
    try:
        # Unpacked extensions run in developer mode only.
        restart()
        wait_for(filters, 60, 'uBlock Origin to filter')
        tab = Tab(f'{site}/link')
        run('link', run_link, tab, extension)
        link_y = next((e['y'] for e in tab.run('seen', extension)), 0)
        run('cancelled', run_cancelled, tab, extension)
        run('tap', run_tap, tab, extension)
        tab.close()
        tab = Tab(f'{site}/framed')
        run('frame', run_frame, tab, extension, link_y)
        tab.close()
        tab = Tab(f'{site}/slow')
        run('long animation frame', run_slow, tab, extension)
        tab.close()
        tab = Tab(f'{site}/block')
        run("uBlock Origin's Block element", run_ublock, tab)
        tab.close()
    finally:
        developer_mode(was_developer_mode)
        shell(f'rm -rf {COMMAND_LINE} {EXTENSION}')
        shell(f'am force-stop {PACKAGE}')
        adb('reverse', '--remove', f'tcp:{port}')
        server.shutdown()
    print(f'{len(failures)} failed: {", ".join(failures)}' if failures else 'all passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
