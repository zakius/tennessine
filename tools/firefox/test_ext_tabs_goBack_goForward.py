"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_goBack_goForward.html.

The add-on's code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest


class TabsGoBackGoForwardTest(FirefoxTest):

    def test_01_tabs_goBack_goForward(self):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
            },
            files={
                'tab1.html': '''<head>
              <meta charset=UTF-8">
              <title>tab1</title>
            </head>''',
                'tab2.html': '''<head>
              <meta charset=UTF-8">
              <title>tab2</title>
            </head>''',
            },
            background=JS(r'''async function background() {
            let tabUpdatedCount = 0;
            let tab = {};

            browser.tabs.onUpdated.addListener(
              async (tabId, changeInfo, tabInfo) => {
                if (
                  changeInfo.status !== "complete" ||
                  tabId !== tab.id ||
                  tabInfo.url === "about:blank"
                ) {
                  return;
                }

                tabUpdatedCount++;
                switch (tabUpdatedCount) {
                  case 1:
                    browser.test.assertEq(
                      "tab1",
                      tabInfo.title,
                      "tab1 is found as expected"
                    );
                    browser.tabs.update(tabId, { url: "tab2.html" });
                    break;

                  case 2:
                    browser.test.assertEq(
                      "tab2",
                      tabInfo.title,
                      "tab2 is found as expected"
                    );
                    browser.tabs.update(tabId, { url: "tab1.html" });
                    break;

                  case 3:
                    browser.test.assertEq(
                      "tab1",
                      tabInfo.title,
                      "tab1 is found as expected"
                    );
                    browser.tabs.goBack();
                    break;

                  case 4:
                    browser.test.assertEq(
                      "tab2",
                      tabInfo.title,
                      "tab2 is found after navigating backward with empty parameter"
                    );
                    browser.tabs.goBack(tabId);
                    break;

                  case 5:
                    browser.test.assertEq(
                      "tab1",
                      tabInfo.title,
                      "tab1 is found after navigating backward with tabId as parameter"
                    );
                    browser.tabs.goForward();
                    break;

                  case 6:
                    browser.test.assertEq(
                      "tab2",
                      tabInfo.title,
                      "tab2 is found after navigating forward with empty parameter"
                    );
                    browser.tabs.goForward(tabId);
                    break;

                  case 7:
                    browser.test.assertEq(
                      "tab1",
                      tabInfo.title,
                      "tab1 is found after navigating forward with tabId as parameter"
                    );
                    await browser.tabs.remove(tabId);
                    browser.test.notifyPass("tabs.goBack.goForward");
                    break;

                  default:
                    break;
                }
              }
            );

            tab = await browser.tabs.create({ url: "tab1.html", active: true });
          }'''))

        extension.startup()
        extension.await_finish('tabs.goBack.goForward')
        extension.unload()
