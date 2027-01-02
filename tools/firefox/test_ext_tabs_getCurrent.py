"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_getCurrent.html.

The add-on's code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsGetCurrentTest(FirefoxTest):

    def test_01_getCurrent(self):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
            },
            files={
                'tab.js': JS(r'''function() {
        const url = document.location.href;

        browser.tabs.getCurrent().then(currentTab => {
          browser.test.assertEq(currentTab.url, url, "getCurrent in non-active background tab");

          // Activate the tab.
          browser.tabs.onActivated.addListener(function listener({tabId}) {
            if (tabId == currentTab.id) {
              browser.tabs.onActivated.removeListener(listener);

              browser.tabs.getCurrent().then(currentTab => {
                browser.test.assertEq(currentTab.id, tabId, "in active background tab");
                browser.test.assertEq(currentTab.url, url, "getCurrent in non-active background tab");

                browser.test.sendMessage("tab-finished");
              });
            }
          });
          browser.tabs.update(currentTab.id, {active: true});
        });
      }'''),
                'tab.html': '<head><meta charset="utf-8"><script src="tab.js"></script></head>',
            },
            background=JS(r'''function() {
      browser.tabs.getCurrent().then(tab => {
        browser.test.assertEq(tab, undefined, "getCurrent in background script");
        browser.test.sendMessage("background-finished");
      });

      browser.tabs.create({url: "tab.html", active: false});
    }'''))

        extension.startup()

        extension.await_message('background-finished')
        extension.await_message('tab-finished')

        # The extension tab is automatically closed when the extension unloads.
        extension.unload()
