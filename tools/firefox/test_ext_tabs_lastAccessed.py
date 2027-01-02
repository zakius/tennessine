"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_lastAccessed.html.

The add-on's code is Firefox's, as it is. Firefox skips this test on Android,
where it has no tab.lastAccessed yet (bug 2032927); this browser has it."""

from extension_test_utils import JS, FirefoxTest


class TabsLastAccessedTest(FirefoxTest):

    def test_01_testLastAccessed(self):
        # The browser's clock, as Firefox's test reads it.
        past = self.home_page('Date.now()')

        self.window_open('https://example.com/?1')
        self.window_open('https://example.com/?2')

        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
            },
            background=JS(r'''async function background() {
      browser.test.onMessage.addListener(async function(msg, past) {
        if (msg !== "past") {
          return;
        }

        const [tab1] = await browser.tabs.query({url: "https://example.com/?1"});
        const [tab2] = await browser.tabs.query({url: "https://example.com/?2"});

        browser.test.assertTrue(tab1 && tab2, "Expected tabs were found");

        const now = Date.now();

        browser.test.assertTrue(typeof tab1.lastAccessed == "number",
                                "tab1 lastAccessed should be a number");

        browser.test.assertTrue(typeof tab2.lastAccessed == "number",
                                "tab2 lastAccessed should be a number");

        browser.test.assertTrue(past <= tab1.lastAccessed &&
                                tab1.lastAccessed <= tab2.lastAccessed &&
                                tab2.lastAccessed <= now,
                                "lastAccessed timestamps are recent and in the right order");

        await browser.tabs.remove([tab1.id, tab2.id]);

        browser.test.notifyPass("tabs.lastAccessed");
      });
    }'''))

        extension.startup()
        extension.send_message('past', past)
        extension.await_finish('tabs.lastAccessed')
        extension.unload()
