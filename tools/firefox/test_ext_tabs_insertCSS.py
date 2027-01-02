"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_insertCSS.html.

The add-on's code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsInsertCSSTest(FirefoxTest):

    def test_01_testExecuteScript(self):
        win = self.window_open('http://mochi.test:8888/')
        win.wait_load()

        extension = self.load_extension(
            manifest={
                'permissions': ['http://mochi.test/'],
            },
            background=JS(r'''async function background() {
    const tasks = [
      {
        description: "CSS as moz-extension:// url",
        background: "rgba(0, 0, 0, 0)",
        foreground: "rgb(0, 113, 4)",
        promise: () => {
          return browser.tabs.insertCSS({
            file: "file2.css",
          });
        },
      },
      {
        description: "CSS as code snippet string",
        background: "rgb(42, 42, 42)",
        foreground: "rgb(0, 113, 4)",
        promise: () => {
          return browser.tabs.insertCSS({
            code: "* { background: rgb(42, 42, 42) }",
          });
        },
      },
      {
        description: "last of two author CSS wins",
        background: "rgb(42, 42, 42)",
        foreground: "rgb(0, 113, 4)",
        promise: async () => {
          await browser.tabs.insertCSS({
            code: "* { background: rgb(100, 100, 100) !important }",
            cssOrigin: "author",
          });
          await browser.tabs.insertCSS({
            code: "* { background: rgb(42, 42, 42) !important }",
            cssOrigin: "author",
          });
        },
      },
      {
        description: "user CSS has higher priority",
        background: "rgb(100, 100, 100)",
        foreground: "rgb(0, 113, 4)",
        promise: async () => {
          // User has higher importance
          await browser.tabs.insertCSS({
            code: "* { background: rgb(100, 100, 100) !important }",
            cssOrigin: "user",
          });
          await browser.tabs.insertCSS({
            code: "* { background: rgb(42, 42, 42) !important }",
            cssOrigin: "author",
          });
        },
      },
    ];

    function checkCSS() {
      const computedStyle = window.getComputedStyle(document.body);
      return [computedStyle.backgroundColor, computedStyle.color];
    }

    try {
      for (const {background, description, foreground, promise} of tasks) {
        browser.test.log(`Run test case: ${description}`);
        let result = await promise();

        browser.test.assertEq(undefined, result, "Expected callback result");

        [result] = await browser.tabs.executeScript({
          code: `(${checkCSS})()`,
        });

        browser.test.assertEq(background, result[0], "Expected background color");
        browser.test.assertEq(foreground, result[1], "Expected foreground color");
      }

      browser.test.notifyPass("insertCSS");
    } catch (e) {
      browser.test.fail(`Error: ${e} :: ${e.stack}`);
      browser.test.notifyFail("insertCSS");
    }
  }'''),
            files={
                'file2.css': '* { color: rgb(0, 113, 4) }',
            })

        extension.startup()

        extension.await_finish('insertCSS')

        extension.unload()

        win.close()
