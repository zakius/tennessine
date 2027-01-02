"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_get.html.

The add-on's code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsGetTest(FirefoxTest):

    def test_01_get(self):
        extension = self.load_extension(
            background=JS(r'''async function background() {
      const tab1 = await browser.tabs.create({});
      const tab2 = await browser.tabs.create({});
      browser.test.assertEq(tab1.id, (await browser.tabs.get(tab1.id)).id, "tabs.get should return tab with given id");
      browser.test.assertEq(tab2.id, (await browser.tabs.get(tab2.id)).id, "tabs.get should return tab with given id");
      await browser.tabs.remove(tab1.id);
      await browser.tabs.remove(tab2.id);
      browser.test.notifyPass("tabs.get");
    }'''))

        extension.startup()
        extension.await_finish('tabs.get')
        extension.unload()
