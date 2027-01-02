"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_query.html.

The add-ons' code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsQueryTest(FirefoxTest):

    def test_01_query_index(self):
        extension = self.load_extension(
            background=JS(r'''function() {
      browser.tabs.onCreated.addListener(async function({index, windowId, id}) {
        browser.test.assertThrows(
          () => browser.tabs.query({index: -1}),
          /-1 is too small \(must be at least 0\)/,
          "tab indices must be non-negative");

        let tabs = await browser.tabs.query({index, windowId});
        browser.test.assertEq(tabs.length, 1, `Got one tab at index ${index}`);
        browser.test.assertEq(tabs[0].id, id, "The tab is the right one");

        tabs = await browser.tabs.query({index: 1e5, windowId});
        browser.test.assertEq(tabs.length, 0, "There is no tab at this index");

        browser.test.notifyPass("tabs.query");
      });
    }'''))

        extension.startup()
        win = self.window_open('http://example.com')
        extension.await_finish('tabs.query')
        win.close()
        extension.unload()

    def test_02_query_windowType(self):
        """window.open() with the popup feature opens a normal tab on Android
        (Firefox's bug 2032367)."""
        extension = self.load_extension(
            background=JS(r'''function() {
      browser.tabs.onCreated.addListener(async ({ id }) => {
        let tabs = await browser.tabs.query({ windowType: "normal" });
        browser.test.assertEq(
          tabs.filter(t => t.id === id).length,
          1,
          "window.open() with popup is a normal type, not a popup"
        );
        browser.test.assertDeepEq(
          await browser.tabs.query({ windowType: "popup" }),
          [],
          "There are no tabs with windowType popup on Android"
        );
        browser.test.sendMessage("done");
      });
    }'''))

        extension.startup()
        win = self.window_open('http://example.com', '', 'popup')
        extension.await_message('done')
        win.close()
        extension.unload()
