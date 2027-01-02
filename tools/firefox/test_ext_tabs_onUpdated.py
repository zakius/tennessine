"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_onUpdated.html.

The add-ons' code is Firefox's, as it is."""

from extension_test_utils import JS, FirefoxTest

DIR = '/tests/mobile/shared/components/extensions/test/mochitest'
# Firefox's context_tabs_onUpdated_page.html and context_tabs_onUpdated_iframe.html.
PAGE = '''<html>
  <head>
    <meta charset="utf-8">
  </head>
  <body>
    <h3>test page</h3>
    <iframe src="about:blank"></iframe>
    <script>
      "use strict";

      window.onmessage = function(evt) {
        if (evt.data === "updated-iframe-url") {
          window.postMessage("frame-updated", "*");
        }
      };
      window.onload = function() {
        document.querySelector("iframe").setAttribute("src", "context_tabs_onUpdated_iframe.html");
      };
    </script>
  </body>
</html>'''
IFRAME = '''<html>
  <head>
    <meta charset="utf-8">
  </head>
  <body>
    <h3>test iframe</h3>
    <script>
      "use strict";

      window.onload = function() {
        window.onhashchange = function() {
          window.parent.postMessage("updated-iframe-url", "*");
        };
        // NOTE: without the this setTimeout the location change is not fired
        // even without the "fire only for top level windows" fix
        setTimeout(function() {
          window.location.hash = "updated-iframe-url";
        }, 0);
      };
    </script>
  </body>
</html>'''


class TabsOnUpdatedTest(FirefoxTest):
    routes = {
        f'{DIR}/context_tabs_onUpdated_page.html': PAGE,
        f'{DIR}/context_tabs_onUpdated_iframe.html': IFRAME,
    }

    def test_01_onUpdated(self):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
                'content_scripts': [{
                    'matches': ['http://mochi.test/*/context_tabs_onUpdated_page.html'],
                    'js': ['content-script.js'],
                    'run_at': 'document_start',
                }],
            },
            background=JS(r'''function() {
      const pageURL = "http://mochi.test:8888/tests/mobile/shared/components/extensions/test/mochitest/context_tabs_onUpdated_page.html";

      const expectedSequence = [
        {status: "loading"},
        {status: "loading", url: pageURL},
        {status: "complete"},
      ];

      const collectedSequence = [];

      let tabId;
      browser.tabs.onUpdated.addListener(function(tabId, updatedInfo) {
        // onUpdated also fires with updatedInfo.faviconUrl, so explicitly
        // check for updatedInfo.status before recording the event.
        if ("status" in updatedInfo) {
          collectedSequence.push(updatedInfo);
        }
      });

      browser.runtime.onMessage.addListener(async () => {
        if (collectedSequence.length !== expectedSequence.length) {
          browser.test.assertEq(
            JSON.stringify(expectedSequence),
            JSON.stringify(collectedSequence),
            "got unexpected number of updateInfo data"
          );
        } else {
          for (let i = 0; i < expectedSequence.length; i++) {
            browser.test.assertEq(
              expectedSequence[i].status,
              collectedSequence[i].status,
              "check updatedInfo status"
            );
            if (expectedSequence[i].url || collectedSequence[i].url) {
              browser.test.assertEq(
                expectedSequence[i].url,
                collectedSequence[i].url,
                "check updatedInfo url"
              );
            }
          }
        }

        await browser.tabs.remove(tabId);
        browser.test.notifyPass("tabs.onUpdated");
      });

      browser.tabs.create({url: pageURL}).then(tab => {
        tabId = tab.id;
      });
    }'''),
            files={
                'content-script.js': '''
        window.addEventListener("message", function(evt) {
          if (evt.data == "frame-updated") {
            browser.runtime.sendMessage("load-completed");
          }
        }, true);
      ''',
            })

        extension.startup()
        extension.await_finish('tabs.onUpdated')

        extension.unload()

    def check_update(self, background, permissions=('tabs', 'http://mochi.test/')):
        extension = self.load_extension(manifest={'permissions': list(permissions)},
                                        background=JS(background))

        extension.startup()
        extension.await_finish('finish')

        extension.unload()

    def test_02_url(self):
        self.check_update(r'''function background() {
    // Create a new tab for testing update.
    browser.tabs.create({}, function(tab) {
      browser.tabs.onUpdated.addListener(async function onUpdated(tabId, changeInfo) {
        // Check callback
        browser.test.assertEq(tabId, tab.id, "Check tab id");
        browser.test.log("onUpdate: " + JSON.stringify(changeInfo));
        if ("url" in changeInfo) {
          browser.test.assertEq("about:blank", changeInfo.url,
                                "Check changeInfo.url");
          browser.tabs.onUpdated.removeListener(onUpdated);
          // Remove created tab.
          await browser.tabs.remove(tabId);
          browser.test.notifyPass("finish");
        }
      });
      browser.tabs.update(tab.id, {url: "about:blank"});
    });
  }''')

    def test_03_title(self):
        self.check_update(r'''async function background() {
    const url = "http://mochi.test:8888/tests/mobile/shared/components/extensions/test/mochitest/context_tabs_onUpdated_page.html";
    const tab = await browser.tabs.create({url});

    browser.tabs.onUpdated.addListener(async function onUpdated(tabId, changeInfo) {
      browser.test.assertEq(tabId, tab.id, "Check tab id");
      browser.test.log(`onUpdated: ${JSON.stringify(changeInfo)}`);
      if ("title" in changeInfo && changeInfo.title === "New Message (1)") {
        browser.test.log("changeInfo.title is correct");
        browser.tabs.onUpdated.removeListener(onUpdated);
        await browser.tabs.remove(tabId);
        browser.test.notifyPass("finish");
      }
    });

    browser.tabs.executeScript(tab.id, {code: "document.title = 'New Message (1)'"});
  }''')

    def test_04_without_tabs_permission(self):
        self.check_update(r'''async function background() {
    const url = "http://mochi.test:8888/tests/mobile/shared/components/extensions/test/mochitest/context_tabs_onUpdated_page.html";
    const tab = await browser.tabs.create({url});
    let count = 0;

    browser.tabs.onUpdated.addListener(async function onUpdated(tabId, changeInfo) {
      browser.test.assertEq(tabId, tab.id, "Check tab id");
      browser.test.log(`onUpdated: ${JSON.stringify(changeInfo)}`);

      browser.test.assertFalse("url" in changeInfo, "url should not be included without tabs permission");
      browser.test.assertFalse("favIconUrl" in changeInfo, "favIconUrl should not be included without tabs permission");
      browser.test.assertFalse("title" in changeInfo, "title should not be included without tabs permission");

      if (changeInfo.status == "complete") {
        count++;
        if (count === 2) {
          browser.test.log("Reload complete");
          browser.tabs.onUpdated.removeListener(onUpdated);
          await browser.tabs.remove(tabId);
          browser.test.notifyPass("finish");
        }
      }
    });

    browser.tabs.reload(tab.id);
  }''', permissions=())
