"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_executeScript_bad.html.

The add-ons' code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest

HAS_NO_PERMISSION = r'''async function background(contentSetup) {
    browser.test.onMessage.addListener(async msg => {
      browser.test.assertEq(msg, "execute-script");

      await browser.test.assertRejects(browser.tabs.executeScript({
        file: "script.js",
      }), /Missing host permission for the tab/);

      browser.test.notifyPass("executeScript");
    });

    await contentSetup();

    browser.test.sendMessage("ready");
  }'''


class TabsExecuteScriptBadTest(FirefoxTest):

    def check_has_no_permission(self, permissions):
        extension = self.load_extension(
            manifest={'permissions': permissions},
            background=JS(HAS_NO_PERMISSION, '() => Promise.resolve()'),
            files={
                'script.js': JS(r'''function() {
        browser.runtime.sendMessage("first script ran");
      }'''),
            })

        extension.startup()
        extension.await_message('ready')

        extension.send_message('execute-script')

        extension.await_finish('executeScript')
        extension.unload()

    def test_01_testBadPermissions(self):
        win = self.window_open('http://mochi.test:8888/')

        # Test no special permissions
        self.check_has_no_permission([])

        # Test tabs permissions
        self.check_has_no_permission(['tabs'])

        win.close()

    def test_02_testBadURL(self):
        extension = self.load_extension(
            manifest={
                'permissions': ['<all_urls>'],
            },
            background=JS(r'''async function background() {
    const promises = [
      new Promise(resolve => {
        browser.tabs.executeScript({
          file: "http://example.com/script.js",
        }, result => {
          browser.test.assertEq(undefined, result, "Result value");

          browser.test.assertTrue(browser.runtime.lastError instanceof Error,
                                  "runtime.lastError is Error");

          browser.test.assertTrue(browser.runtime.lastError instanceof Error,
                                  "runtime.lastError is Error");

          browser.test.assertEq(
            "Files to be injected must be within the extension",
            browser.runtime.lastError && browser.runtime.lastError.message,
            "runtime.lastError value");

          browser.test.assertEq(
            "Files to be injected must be within the extension",
            browser.runtime.lastError && browser.runtime.lastError.message,
            "runtime.lastError value");

          resolve();
        });
      }),

      browser.tabs.executeScript({
        file: "http://example.com/script.js",
      }).catch(error => {
        browser.test.assertTrue(error instanceof Error, "Error is Error");

        browser.test.assertEq(null, browser.runtime.lastError,
                              "runtime.lastError value");

        browser.test.assertEq(null, browser.runtime.lastError,
                              "runtime.lastError value");

        browser.test.assertEq(
          "Files to be injected must be within the extension",
          error && error.message,
          "error value");
      }),
    ];

    await Promise.all(promises);

    browser.test.notifyPass("executeScript-lastError");
  }'''))

        extension.startup()

        extension.await_finish('executeScript-lastError')

        extension.unload()
