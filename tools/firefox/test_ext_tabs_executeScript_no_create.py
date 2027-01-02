"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_executeScript_no_create.html.

The add-on's code is Firefox's, as it is. Firefox wants this test to run
without one that calls tabs.create(): each port has a browser start of its
own."""

from extension_test_utils import JS, FirefoxTest

DIR = '/tests/mobile/shared/components/extensions/test/mochitest'
# Firefox's file_iframe_document.html.
IFRAME_DOCUMENT = '''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title></title>
</head>
<body>
  <iframe src="/"></iframe>
  <iframe src="about:blank"></iframe>
</body>
</html>'''


class TabsExecuteScriptNoCreateTest(FirefoxTest):
    routes = {f'{DIR}/file_iframe_document.html': IFRAME_DOCUMENT}

    def test_01_testExecuteScriptAtOnUpdated(self):
        url = f'http://mochi.test:8888{DIR}/file_iframe_document.html'

        extension = self.load_extension(
            manifest={
                'permissions': ['http://mochi.test/', 'tabs'],
            },
            background=JS(r'''function background() {
    // Using variables to prevent listeners from running more than once, instead
    // of removing the listener. This is to minimize any IPC, since the bug that
    // is being tested is sensitive to timing.
    let ignore = false;
    let url;
    browser.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
      if (url && changeInfo.status === "loading" && tab.url === url && !ignore) {
        ignore = true;
        browser.tabs.executeScript(tabId, {
          code: "document.URL",
        }).then(results => {
          browser.test.assertEq(url, results[0], "Content script should run");
          browser.test.notifyPass("executeScript-at-onUpdated");
        }, error => {
          browser.test.fail(`Unexpected error: ${error} :: ${error.stack}`);
          browser.test.notifyFail("executeScript-at-onUpdated");
        });
        // (running this log call after executeScript to minimize IPC between
        //  onUpdated and executeScript.)
        browser.test.log(`Found expected navigation to ${url}`);
      } else {
        // The bug occurs when executeScript is called before a tab is
        // initialized.
        browser.tabs.executeScript(tabId, {code: ""});
      }
    });
    browser.test.onMessage.addListener(testUrl => {
      url = testUrl;
      browser.test.sendMessage("open-test-tab");
    });
  }'''))

        extension.startup()

        extension.send_message(url)
        extension.await_message('open-test-tab')

        tab = self.window_open(url)
        extension.await_finish('executeScript-at-onUpdated')

        extension.unload()

        tab.close()
