"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_autoDiscardable.html.

The add-on's code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsAutoDiscardableTest(FirefoxTest):

    def test_01_autoDiscardable(self):
        extension = self.load_extension(
            background=JS(r'''async function background() {
      const tab = await browser.tabs.create({});
      browser.test.assertTrue(tab.autoDiscardable, "autoDiscardable should be true on Android");
      browser.test.assertThrows(() => browser.tabs.query({ autoDiscardable: true }),
      /Unexpected property "autoDiscardable"/,
      `tabs.query with autoDiscardable should error out on Android`);
      browser.test.assertThrows(() => browser.tabs.update(tab.id, { autoDiscardable: true }),
      /Unexpected property "autoDiscardable"/,
      `tabs.update with autoDiscardable should error out on Android`);
      await browser.tabs.remove(tab.id); // Cleanup
      browser.test.notifyPass("tabs.autoDiscardable");
    }'''))

        extension.startup()
        extension.await_finish('tabs.autoDiscardable')
        extension.unload()
