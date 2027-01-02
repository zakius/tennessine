"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_executeScript_runAt.html.

The add-on's code is Firefox's, as it is, with its DEBUG as in a release build.
file_slowed_document() is Firefox's file_slowed_document.sjs."""

import random
import time
import urllib.parse

from extension_test_utils import JS, FirefoxTest

DIR = '/tests/mobile/shared/components/extensions/test/mochitest'


def file_slowed_document(request):
    request.send_response(200)
    request.send_header('Content-Type', 'text/html')
    request.send_header('Cache-Control', 'no-cache')
    request.end_headers()
    request.wfile.write(b'''<!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="UTF-8">
      <title></title>
    </head>
    <body>
  ''')
    time.sleep(2)
    if 'with-iframe' in urllib.parse.urlparse(request.path).query:
        request.wfile.write(
            f'<iframe src="file_slowed_document.sjs?r={random.random()}"></iframe>'.encode())
    request.wfile.write(b'</body></html>')


class TabsExecuteScriptRunAtTest(FirefoxTest):
    routes = {f'{DIR}/file_slowed_document.sjs': file_slowed_document}

    def test_01_testExecuteScript(self):
        win = self.window_open('about:blank')

        extension = self.load_extension(
            manifest={
                'permissions': ['http://mochi.test/', 'tabs'],
            },
            background=JS(r'''async function background(DEBUG) {
    let tab;

    const BASE = "http://mochi.test:8888/tests/mobile/shared/components/extensions/test/mochitest/";
    const URL = BASE + "file_slowed_document.sjs";

    const MAX_TRIES = 30;

    const onUpdatedPromise = (tabId, url, status) => {
      return new Promise(resolve => {
        browser.tabs.onUpdated.addListener(function listener(_, changed, tab) {
          if (tabId == tab.id && changed.status == status && tab.url == url) {
            browser.tabs.onUpdated.removeListener(listener);
            resolve();
          }
        });
      });
    };

    try {
      [tab] = await browser.tabs.query({active: true, currentWindow: true});

      let success = false;
      for (let tries = 0; !success && tries < MAX_TRIES; tries++) {
        const url = `${URL}?with-iframe&r=${Math.random()}`;

        const loadingPromise = onUpdatedPromise(tab.id, url, "loading");
        const completePromise = onUpdatedPromise(tab.id, url, "complete");

        // TODO: Test allFrames and frameId.

        await browser.tabs.update({url});
        await loadingPromise;

        const states = await Promise.all([
          // Send the executeScript requests in the reverse order that we expect
          // them to execute in, to avoid them passing only because of timing
          // races.
          browser.tabs.executeScript({
            code: "document.readyState",
            runAt: "document_idle",
          }),
          browser.tabs.executeScript({
            code: "document.readyState",
            runAt: "document_end",
          }),
          browser.tabs.executeScript({
            code: "document.readyState",
            runAt: "document_start",
          }),
        ].reverse());

        browser.test.log(`Got states: ${states}`);

        // Make sure that none of our scripts executed earlier than expected,
        // regardless of retries.
        browser.test.assertTrue(states[1] == "interactive" || states[1] == "complete",
                                `document_end state is valid: ${states[1]}`);
        browser.test.assertTrue(states[2] == "interactive" || states[2] == "complete",
                                `document_idle state is valid: ${states[2]}`);

        // If we have the earliest valid states for each script, we're done.
        // Otherwise, try again.
        success = ((states[0] == "loading" || DEBUG) &&
                   states[1] == "interactive" &&
                   (states[2] == "interactive" || states[2] == "complete"));

        await completePromise;
      }

      browser.test.assertTrue(success, "Got the earliest expected states at least once");

      browser.test.notifyPass("executeScript-runAt");
    } catch (e) {
      browser.test.fail(`Error: ${e} :: ${e.stack}`);
      browser.test.notifyFail("executeScript-runAt");
    }
  }''', 'false'))

        extension.startup()

        extension.await_finish('executeScript-runAt')

        extension.unload()

        win.close()
