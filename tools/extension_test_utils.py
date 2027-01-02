"""Firefox's ExtensionTestUtils on the emulator, for Firefox for Android's own
WebExtensions tests (dubna's webextensions/README.md, "Test score"; the ports
are in firefox/, and firefox_tests.py runs them).

A port keeps the add-on's code and its `browser.test` calls as Firefox has
them, and turns the test's own steps into Python:

    extension = self.load_extension(manifest={...}, background=JS('''() => {
        browser.test.sendMessage("background-done");
    }'''))
    extension.startup()
    extension.await_message('background-done')
    extension.unload()

oganesson's tools/e2e/extension_test_utils.py is the same for the desktop
browser, and TEST_API follows its copy of Firefox's ext-test.js.

DevTools on Android can't load an add-on (no Extensions domain), so the browser
starts with placeholder add-ons, the slots, from --load-extension. startup()
puts the test's add-on in a slot's folder and reloads it from there, as
chrome://extensions' reload button does. unload() disables it, which unloads it
and closes its tabs, and puts the placeholder back.

browser.test reports to the test through console messages, which the test reads
through one DevTools connection that attaches to every page as it opens.
"""
import base64
import http.server
import json
import select
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from extensions_test import COMMAND_LINE, developer_mode, restart, serve
from screenshots import DEVTOOLS_PORT, PACKAGE, Devtools, adb, shell
from xpi_install_test import extension_id, uninstall, wait_uninstalled

DEVICE_FOLDER = '/data/local/tmp/firefox-tests'
# The add-ons a test can have loaded at once.
SLOTS = 2
PLACEHOLDER = 'Firefox test slot'
# The test's own page, as Firefox's mochitest page is at this origin.
HOME = 'http://mochi.test:8888/'
# How long a test waits for the browser or an add-on: a page on the emulator can
# take 15 s and more to show (xpi_install_test.SLOW_START).
TIMEOUT = 60
# A test class's browser_args for terminate_background(): an idle event page
# stops after 15 seconds instead of 35 (dubna's firefox_event_page.h).
EVENT_PAGE_ARGS = ('--firefox-event-page-idle-time=10000',)

TEST_API_FILE = 'fxtest-api.js'
# %TOKEN% tells this add-on's reports from others'.
TEST_API = r'''(() => {
  if (browser.test?.__fxtest) {
    return;
  }
  // DevTools gives a page's earlier messages again to a session that attaches
  // later, so each report has a name of its own.
  const page = Math.random();
  let reports = 0;
  const report = (kind, ...args) =>
    console.log("__fxtest__" + JSON.stringify(
      {token: "%TOKEN%", id: `${page}-${reports++}`, kind, args}, (key, value) =>
        value instanceof Error ? {name: value.name, message: value.message} : value));

  const errorMatches = (error, expectedError) => {
    if (typeof error !== "object" || error == null || typeof error.message !== "string") {
      return false;
    }
    return typeof expectedError === "string"
      ? error.message === expectedError
      : expectedError.test(error.message);
  };
  const isPlainObject = v => Object.prototype.toString.call(v) === "[object Object]";
  const notJSON = v => v === undefined || (typeof v === "number" && !isFinite(v));
  const deepEquals = (a, b) => {
    const replacer = (key, value) => {
      if (typeof value == "object" && value !== null && !Array.isArray(value)) {
        if (isPlainObject(value)) {
          return Object.fromEntries(Object.keys(value).sort().map(k => [k, value[k]]));
        }
        throw new Error(`Unsupported obj type: ${Object.prototype.toString.call(value)}`);
      }
      return notJSON(value) ? `#NOT_JSON_SERIALIZABLE#${value}` : value;
    };
    return JSON.stringify(a, replacer) === JSON.stringify(b, replacer);
  };
  const toSource = value => {
    try {
      return JSON.stringify(value) ?? String(value);
    } catch (e) {
      return String(value);
    }
  };
  const assertTrue = (value, msg) => report("test-result", Boolean(value), String(msg));
  const listeners = new Map();
  globalThis.__fxtestDeliver = args => {
    for (const listener of listeners.values()) {
      listener(...args);
    }
  };

  const test = {
    __fxtest: true,
    sendMessage: (...args) => report("test-message", ...args),
    notifyPass: msg => report("test-done", true, msg),
    notifyFail: msg => report("test-done", false, msg),
    log: msg => report("test-log", msg),
    fail: msg => assertTrue(false, msg),
    succeed: msg => assertTrue(true, msg),
    assertTrue: (value, msg) => assertTrue(value, msg),
    assertFalse: (value, msg) => assertTrue(!value, msg),
    assertDeepEq(expected, actual, msg) {
      assertTrue(deepEquals(actual, expected),
                 `${msg} - Expected: ${toSource(expected)}, Actual: ${toSource(actual)}`);
    },
    assertEq(expected, actual, msg) {
      const different = expected !== actual && String(expected) === String(actual);
      assertTrue(expected === actual, `${msg} - Expected: ${String(expected)}, ` +
                 `Actual: ${String(actual)}${different ? " (different)" : ""}`);
    },
    assertRejects(promise, expectedError, msg) {
      return Promise.resolve(promise).then(
        () => assertTrue(false, `Promise resolved, expected rejection '${expectedError}': ${msg}`),
        error => assertTrue(errorMatches(error, expectedError),
                            `Promise rejected, expecting '${expectedError}', got '${error}': ${msg}`));
    },
    assertThrows(func, expectedError, msg) {
      try {
        func();
      } catch (error) {
        assertTrue(errorMatches(error, expectedError),
                   `Function threw, expecting '${expectedError}', got '${error}': ${msg}`);
        return;
      }
      assertTrue(false, `Function did not throw, expected '${expectedError}': ${msg}`);
    },
    onMessage: {
      addListener(callback) {
        listeners.set(callback, (...args) => {
          try {
            callback(...args);
          } catch (e) {
            assertTrue(false, `${e}\n${e.stack}`);
          }
        });
      },
      removeListener: callback => listeners.delete(callback),
      hasListener: callback => listeners.has(callback),
    },
  };
  for (const namespace of [browser, chrome]) {
    Object.defineProperty(namespace, "test", {value: test, configurable: true});
  }
  addEventListener("load", () => report("ready"), {once: true});
})();
'''

NOT_FOUND = '<!DOCTYPE html><title>404 Not Found</title><h1>404 Not Found</h1>'


class JS:
    """A function's source, which runs as `(source)(args)`, as Firefox's tests
    pass a function for the background or a file. Each of `args` is JavaScript
    source too."""

    def __init__(self, source, *args):
        self.source = source
        self.args = args

    def __str__(self):
        return f'({self.source.strip()})({", ".join(self.args)});'


def generate_files(manifest, background, files):
    """The add-on's files, as Firefox's ExtensionTestCommon.generateFiles()
    makes them, with the test API first in its background, pages and content
    scripts."""
    files = {name: str(text) for name, text in (files or {}).items()}
    manifest = {'name': 'Generated extension', 'manifest_version': 2, 'version': '1.0',
                **json.loads(json.dumps(manifest or {}))}
    gecko = manifest.setdefault('browser_specific_settings', {}).setdefault('gecko', {})
    gecko.setdefault('id', '{' + str(uuid.uuid4()) + '}')
    if background is not None:
        name = f'{uuid.uuid4()}.js'
        manifest.setdefault('background', {})['scripts'] = [TEST_API_FILE, name]
        files[name] = str(background)
    for script in manifest.get('content_scripts', []):
        script['js'].insert(0, TEST_API_FILE)
    for name in files:
        if name.endswith('.html'):
            # After the doctype: before it, the page would be in quirks mode.
            doctype, found, rest = files[name].partition('<!DOCTYPE html>')
            if not found:
                doctype, rest = '', files[name]
            files[name] = f'{doctype}{found}<script src="/{TEST_API_FILE}"></script>{rest}'
    return manifest, files


class Connection(Devtools):
    """One DevTools connection for the whole browser. It attaches to each page
    and add-on background as it opens, and holds its scripts until the console
    is on, so a report isn't lost when its page closes."""

    def __init__(self):
        adb('forward', f'tcp:{DEVTOOLS_PORT}', 'localabstract:chrome_devtools_remote')
        with urllib.request.urlopen(f'http://127.0.0.1:{DEVTOOLS_PORT}/json/version',
                                    timeout=10) as answer:
            super().__init__(json.loads(answer.read())['webSocketDebuggerUrl'])
        # The session of each target, by the target's ID.
        self.sessions = {}
        # What the add-ons reported, and the rest of the pages' consoles.
        self.reports = []
        self.report_ids = set()
        self.log = []
        self.call('Target.setAutoAttach', autoAttach=True, waitForDebuggerOnStart=True,
                  flatten=True)

    def receive(self):
        message = super().receive()
        method, params = message.get('method'), message.get('params', {})
        if method == 'Target.attachedToTarget':
            self.sessions[params['targetInfo']['targetId']] = params['sessionId']
            for command in ('Runtime.enable', 'Runtime.runIfWaitingForDebugger'):
                self.next_id += 1
                self.send({'id': self.next_id, 'method': command, 'sessionId': params['sessionId']})
        elif method == 'Target.detachedFromTarget':
            self.sessions = {target: session for target, session in self.sessions.items()
                             if session != params['sessionId']}
        elif method == 'Runtime.consoleAPICalled':
            values = [arg.get('value', arg.get('description')) for arg in params['args']]
            if values and str(values[0]).startswith('__fxtest__'):
                report = json.loads(values[0].removeprefix('__fxtest__'))
                if report['id'] not in self.report_ids:
                    self.report_ids.add(report['id'])
                    self.reports.append(report)
            else:
                self.log.append(values)
        elif method == 'Runtime.exceptionThrown':
            details = params['exceptionDetails']
            self.log.append(details.get('exception', {}).get('description', details['text']))
        return message

    def call(self, method, session=None, **params):
        self.next_id += 1
        # receive() sends calls of its own.
        call_id = self.next_id
        message = {'id': call_id, 'method': method, 'params': params}
        if session:
            message['sessionId'] = session
        self.send(message)
        while True:
            answer = self.receive()
            if answer.get('id') == call_id:
                if 'error' in answer:
                    raise RuntimeError(f'{method}: {answer["error"]}')
                return answer['result']
            if session and session not in self.sessions.values():
                raise RuntimeError(f'{method}: the page closed')

    def pump(self, seconds):
        """Reads what the browser sends for up to SECONDS."""
        if select.select([self.sock], [], [], seconds)[0]:
            self.receive()

    def wait_for(self, check, what, timeout=TIMEOUT):
        """CHECK()'s first true result."""
        deadline = time.monotonic() + timeout
        while not (result := check()):
            if time.monotonic() > deadline:
                raise AssertionError(f'timed out after {timeout}s waiting for {what}; '
                                     f'the pages logged: {self.log[-5:]}')
            self.pump(0.2)
        return result

    def targets(self):
        return self.call('Target.getTargets')['targetInfos']

    def tabs(self):
        return [target['targetId'] for target in self.targets() if target['type'] == 'page']

    def add_on_pages(self, extension_id):
        """The add-on's background and tabs."""
        return [target['targetId'] for target in self.targets()
                if target['url'].startswith(f'chrome-extension://{extension_id}/')]

    def flush(self, targets):
        """Reads what each of TARGETS has logged so far: its answer comes after."""
        for target in targets:
            if target in self.sessions:
                try:
                    self.evaluate(target, '0')
                except RuntimeError:
                    pass  # It closed, after its last report.

    def evaluate(self, target, expression, gesture=False):
        """EXPRESSION's value in TARGET, awaited, as JSON."""
        session = self.wait_for(lambda: self.sessions.get(target), 'DevTools to attach')
        result = self.call('Runtime.evaluate', session, expression=expression, awaitPromise=True,
                           returnByValue=True, userGesture=gesture)
        if 'exceptionDetails' in result:
            raise RuntimeError(f'{expression}: {result["exceptionDetails"]}')
        return result['result'].get('value')

    def open_tab(self, url):
        """A new foreground tab at URL, once it has loaded."""
        target = self.call('Target.createTarget', url=url)['targetId']
        self.wait_loaded(target, url)
        return target

    def wait_loaded(self, target, url):
        def loaded():
            try:
                return self.evaluate(target, '[location.href, document.readyState]') == [url, 'complete']
            except RuntimeError:  # The document before it went away.
                return False
        self.wait_for(loaded, f'{url} to load')

    def close_tab(self, target):
        self.call('Target.closeTarget', targetId=target)


class Slot:
    """A folder on the device with an add-on, which the browser loads at its
    start and the tests replace. Its manifest's key keeps its ID, which is the
    same in every run: a slot that a killed run left in the profile is the next
    run's."""

    def __init__(self, folder, name):
        self.folder = folder
        self.name = name
        # The browser hashes the key's bytes and doesn't read them as a key.
        self.key = base64.b64encode(f'Firefox test {name}'.encode()).decode()
        self.id = extension_id(f'Firefox test {name}')
        self.device_folder = f'{DEVICE_FOLDER}/{name}'

    def write(self, manifest, files):
        with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
            files = {**files, 'manifest.json': json.dumps({**manifest, 'key': self.key})}
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            shell(f'rm -rf {self.device_folder}')
            adb('push', tmp, self.device_folder)
            shell(f'chmod -R a+rX {self.device_folder}')

    def write_placeholder(self):
        # With a background, from which xpi_install_test.uninstall() removes it.
        self.write({'name': PLACEHOLDER, 'manifest_version': 2, 'version': '1.0',
                    'background': {'scripts': ['background.js']}},
                   {'background.js': ''})


class Extension:
    """Firefox's ExtensionWrapper: an add-on that a test loads, starts, talks to
    and unloads."""

    def __init__(self, test, manifest, background, files):
        self.test = test
        self.token = uuid.uuid4().hex
        self.manifest, self.files = generate_files(manifest, background, files)
        self.files[TEST_API_FILE] = TEST_API.replace('%TOKEN%', self.token)
        self.slot = None
        self.messages = []
        self.done = []
        self.ready = False

    def startup(self):
        """Loads the add-on, and waits for its background to load."""
        self.slot = self.test.free_slots.pop()
        # First: the test's end frees the slot, also when what follows fails.
        self.test.extensions.append(self)
        self.slot.write(self.manifest, self.files)
        error = self.test.extensions_page(
            f'chrome.developerPrivate.reload("{self.slot.id}",'
            ' {failQuietly: true, populateErrorForUnpacked: true})')
        if error:
            raise AssertionError(f'the add-on did not load: {error["error"]}')
        if self.manifest.get('background'):
            self.test.wait_reports(lambda: self.ready, 'the background to load')

    def handle(self, kind, args):
        if kind == 'ready':
            self.ready = True
        elif kind == 'test-result':
            self.test.check(*args)
        elif kind == 'test-done':
            self.test.check(*args)
            self.done.append(args[1])
        elif kind == 'test-message':
            self.messages.append(args)

    def await_message(self, name):
        """The first value sent with the add-on's NAME message, as Firefox's
        awaitMessage() resolves with."""
        found = self.test.wait_reports(
            lambda: next((m for m in self.messages if m[0] == name), None),
            f'the message {name!r}')
        self.messages.remove(found)
        return found[1] if len(found) > 1 else None

    def await_finish(self, name):
        """Waits for notifyPass() or notifyFail(), and checks its message."""
        self.test.wait_reports(lambda: self.done, 'notifyPass or notifyFail')
        self.test.assertEqual(self.done.pop(0), name, 'test result correct')

    def send_message(self, *args):
        """test.onMessage in the add-on's background and tabs."""
        browser = self.test.browser
        for target in browser.add_on_pages(self.slot.id):
            browser.evaluate(target, f'globalThis.__fxtestDeliver?.({json.dumps(args)})')

    def install_warnings(self):
        """The add-on's install warnings, which are Firefox's manifest warnings.
        In developer mode chrome://extensions has them as manifestErrors."""
        info = self.test.extensions_page(
            f'chrome.developerPrivate.getExtensionInfo({json.dumps(self.slot.id)})')
        return info['installWarnings'] + [error['message'] for error in info['manifestErrors']]

    def terminate_background(self):
        """terminateBackground(): the event page goes idle and stops."""
        browser = self.test.browser
        for target in browser.add_on_pages(self.slot.id):
            # A DevTools session keeps an event page up (ProcessManager).
            if session := browser.sessions.get(target):
                browser.call('Target.detachFromTarget', sessionId=session)
        browser.wait_for(lambda: not browser.add_on_pages(self.slot.id), 'the event page to stop')

    def unload(self, check=True):
        """Unloads the add-on, and frees its slot. With CHECK, messages that no
        one awaited fail the test, as in Firefox."""
        browser = self.test.browser
        pages = browser.add_on_pages(self.slot.id)
        if self.manifest.get('content_scripts'):
            pages += [target['targetId'] for target in browser.targets()
                      if target['type'] == 'page' and target['url'].startswith('http')]
        browser.flush(pages)
        self.test.read_reports()
        self.test.extensions.remove(self)
        slot = json.dumps(self.slot.id)
        self.test.extensions_page(f'chrome.management.setEnabled({slot}, false)')
        self.slot.write_placeholder()
        # Without populateErrorForUnpacked: it waits for the add-on to run,
        # which a disabled one doesn't.
        self.test.extensions_page(f'chrome.developerPrivate.reload({slot}, {{failQuietly: true}})')
        browser.wait_for(
            lambda: self.test.extensions_page(f'chrome.developerPrivate.getExtensionInfo({slot})'
                                              '.then(info => info.name, () => null)') == PLACEHOLDER,
            'the slot to be free')
        self.test.extensions_page(f'chrome.management.setEnabled({slot}, true)')
        self.test.free_slots.append(self.slot)
        if check:
            self.test.assertEqual([m[0] for m in self.messages], [], 'message queue is empty')


class Window:
    """A tab that window.open() in the test's page opened."""

    def __init__(self, test, name):
        self.test = test
        self.name = name

    def wait_load(self):
        """Waits for the load event of a page at the test page's origin."""
        self.test.browser.wait_for(
            lambda: self.test.home_page(f'{self.name}.location.href !== "about:blank" && '
                                        f'{self.name}.document.readyState === "complete"'),
            'the opened page to load')

    def close(self):
        self.test.home_page(f'{self.name}.close()')


def handler(routes):
    """The test server's request handler. ROUTES maps a path to an HTML page,
    or to a function of the handler that answers."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            route = routes.get(urllib.parse.urlparse(self.path).path)
            if callable(route):
                route(self)
            else:
                answer(self, NOT_FOUND if route is None else route,
                       status=404 if route is None else 200)

        def log_message(self, *args):
            pass
    return Handler


def answer(request, body, content_type='text/html', status=200):
    request.send_response(status)
    request.send_header('Content-Type', content_type)
    request.send_header('Content-Length', str(len(body.encode())))
    request.end_headers()
    request.wfile.write(body.encode())


class FirefoxTest(unittest.TestCase):
    """A Firefox test file: one start of the browser, and the add-ons its tasks
    load. Its tests are Firefox's add_task() functions, in order (test_01_...,
    test_02_...)."""

    browser_args = ()
    # The pages of http://mochi.test:8888, http://example.com and
    # http://example.net. https://example.com has one page at every path.
    routes = {}

    @classmethod
    def setUpClass(cls):
        adb('root')
        adb('wait-for-device', timeout=30)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.free_slots = [Slot(folder, f'slot{number}') for number in range(SLOTS)]
        slots = list(cls.free_slots)
        cls.addClassCleanup(shell, f'am force-stop {PACKAGE}; rm -rf {COMMAND_LINE} {DEVICE_FOLDER}')
        shell(f'rm -rf {DEVICE_FOLDER}; mkdir -p {DEVICE_FOLDER}; chmod a+rx {DEVICE_FOLDER}')
        for slot in slots:
            slot.write_placeholder()

        server = http.server.ThreadingHTTPServer(
            ('127.0.0.1', 0), handler({'/': '<!DOCTYPE html><title>test page</title><body></body>',
                                       **cls.routes}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tls_server, spki = serve(folder)
        for each in (server, tls_server):
            port = each.server_address[1]
            adb('reverse', f'tcp:{port}', f'tcp:{port}')
            cls.addClassCleanup(adb, 'reverse', '--remove', f'tcp:{port}')
            cls.addClassCleanup(each.shutdown)
        port, tls_port = server.server_address[1], tls_server.server_address[1]
        rules = ','.join([f'MAP mochi.test:8888 127.0.0.1:{port}',
                          f'MAP example.com:80 127.0.0.1:{port}',
                          f'MAP example.net:80 127.0.0.1:{port}',
                          f'MAP example.com:443 127.0.0.1:{tls_port}'])
        # As Firefox's test profile, without HTTPS upgrades (balanced HTTPS-First
        # Mode upgrades too) and the popup blocker.
        args = [f'--host-resolver-rules="{rules}"', f'--ignore-certificate-errors-spki-list={spki}',
                '--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable',
                '--disable-popup-blocking',
                '--load-extension=' + ','.join(slot.device_folder for slot in slots),
                *cls.browser_args]
        (folder / 'command-line').write_text(f'_ {" ".join(args)}\n')
        adb('push', str(folder / 'command-line'), COMMAND_LINE)
        shell(f'chmod 644 {COMMAND_LINE}')
        restart()
        if not developer_mode(True):
            cls.addClassCleanup(developer_mode, False)
            # Unpacked add-ons run in developer mode only.
            restart()

        cls.browser = Connection()
        cls.addClassCleanup(cls.browser.close)
        # Opened first: the test's page stays in front of it.
        cls.extensions_tab = cls.browser.open_tab('chrome://extensions/')
        cls.browser.wait_for(lambda: cls.extensions_page('!!globalThis.chrome?.developerPrivate'),
                             'the API of chrome://extensions')
        for slot in slots:
            # A killed run can have left it disabled.
            cls.enable(slot)
        cls.addClassCleanup(cls.remove_slots, slots)
        cls.home_tab = cls.browser.open_tab(HOME)
        cls.close_other_tabs()

    @classmethod
    def extensions_page(cls, expression):
        """EXPRESSION's value in chrome://extensions, in the background."""
        return cls.browser.evaluate(cls.extensions_tab, expression)

    @classmethod
    def enable(cls, slot):
        cls.extensions_page(f'chrome.management.setEnabled("{slot.id}", true)')

    @classmethod
    def remove_slots(cls, slots):
        """Uninstalls the slots: the profile would keep add-ons whose folders are
        gone."""
        for slot in slots:
            cls.enable(slot)
            # uninstall() needs the background, which starts after the add-on.
            cls.browser.wait_for(lambda: cls.browser.add_on_pages(slot.id),
                                 "the placeholder's background")
            uninstall(slot.id)
        wait_uninstalled(*[slot.id for slot in slots])

    @classmethod
    def home_page(cls, expression):
        """EXPRESSION's value in the test's page, with a user gesture."""
        return cls.browser.evaluate(cls.home_tab, expression, gesture=True)

    @classmethod
    def other_tabs(cls):
        return [tab for tab in cls.browser.tabs() if tab not in (cls.extensions_tab, cls.home_tab)]

    @classmethod
    def close_other_tabs(cls):
        for tab in cls.other_tabs():
            cls.browser.close_tab(tab)
        cls.browser.wait_for(lambda: not cls.other_tabs(), 'the other tabs to close')
        cls.browser.call('Target.activateTarget', targetId=cls.home_tab)
        cls.browser.wait_for(lambda: cls.home_page('!document.hidden'), "the test's page to show")

    def setUp(self):
        self.extensions = []
        self.failures = []

    def tearDown(self):
        # Those a failed test left.
        for extension in list(self.extensions):
            extension.unload(check=False)
        self.check_tabs_closed()
        if self.failures:
            self.fail('browser.test: ' + ' | '.join(self.failures))

    def check_tabs_closed(self):
        """Firefox's chrome_cleanup_script.js, which its head.js runs. After it,
        the test's page is the active tab."""
        try:
            self.browser.wait_for(lambda: not self.other_tabs(), 'the tabs to close', timeout=10)
        except AssertionError:
            self.failures.append('Test left extra tabs')
        self.close_other_tabs()

    def load_extension(self, manifest=None, background=None, files=None):
        return Extension(self, manifest, background, files)

    def window_open(self, *args):
        """window.open() in the test's page, once the new tab is the active one."""
        name = f'window.w{uuid.uuid4().hex}'
        before = self.browser.tabs()
        self.home_page(f'{name} = window.open({", ".join(map(json.dumps, args))}); 0')
        self.browser.wait_for(lambda: set(self.browser.tabs()) - set(before)
                              and self.home_page('document.hidden'), 'the opened tab to show')
        return Window(self, name)

    def check(self, passed, message=None):
        """An assertion of the add-on's: a failed one fails the test when it
        ends, as in Firefox, which runs on and reports every assertion."""
        if not passed:
            self.failures.append(str(message))

    def is_(self, actual, expected, message):
        """Firefox's is(), for the test's own checks."""
        self.check(actual == expected, f'{message} - Expected: {expected}, Actual: {actual}')

    def read_reports(self):
        """Hands the add-ons' new reports to them."""
        # Its answer comes after the events before it.
        self.browser.targets()
        by_token = {extension.token: extension for extension in self.extensions}
        reports, self.browser.reports = self.browser.reports, []
        for report in reports:
            if report['token'] in by_token:
                by_token[report['token']].handle(report['kind'], report['args'])

    def wait_reports(self, check, what):
        def found():
            self.read_reports()
            return check()
        try:
            return self.browser.wait_for(found, what)
        except AssertionError as error:
            # The checks that failed before say why.
            raise AssertionError(' | '.join([*self.failures, str(error)])) from None
