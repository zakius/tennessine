"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_update_url.html.

The add-on's code is Firefox's, except that its tabs.query() also asks for the
active tab. In Firefox for Android each tab is a window of its own, so the last
focused window has only the tab that the test opened; here it has every tab."""

from extension_test_utils import JS, FirefoxTest

DATA_URL_PAGE = '''data:text/html,
    <!DOCTYPE html>
    <html>
      <head>
        <meta charset="utf-8">
      </head>
      <body>
        <h1>data url page</h1>
      </body>
    </html>'''


class TabsUpdateUrlTest(FirefoxTest):

    def check_tabs_update_url(self, existent_tab_url, tabs_update_url, is_error_expected):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
            },
            files={
                'tab.html': '''<!DOCTYPE html>
        <html>
          <head>
            <meta charset="utf-8">
          </head>
          <body>
            <h1>tab page</h1>
          </body>
        </html>''',
            },
            background=JS(r'''function() {
      browser.test.sendMessage("ready", browser.runtime.getURL("tab.html"));

      browser.test.onMessage.addListener(async (msg, tabsUpdateURL, isErrorExpected) => {
        const tabs = await browser.tabs.query({lastFocusedWindow: true, active: true});

        try {
          const tab = await browser.tabs.update(tabs[0].id, {url: tabsUpdateURL});

          browser.test.assertFalse(isErrorExpected, `tabs.update with URL ${tabsUpdateURL} should be rejected`);
          browser.test.assertTrue(tab, "on success the tab should be defined");
        } catch (error) {
          browser.test.assertTrue(isErrorExpected, `tabs.update with URL ${tabsUpdateURL} should not be rejected`);
          browser.test.assertTrue(/^Illegal URL/.test(error.message),
                                  "tabs.update should be rejected with the expected error message");
        }

        browser.test.sendMessage("done");
      });
    }'''))

        extension.startup()

        moz_ext_tab_url = extension.await_message('ready')

        if tabs_update_url == 'self':
            tabs_update_url = moz_ext_tab_url

        tab1 = self.window_open(existent_tab_url)

        extension.send_message('start', tabs_update_url, is_error_expected)
        extension.await_message('done')

        tab1.close()
        extension.unload()
        # The next one's tabs.query() must not find this tab, or a tab before it.
        self.check_tabs_closed()

    def test_01_update_url(self):
        for tabs_update_url, is_error_expected in (
            ('http://example.net', False),
            ('self', False),
            ('about:addons', True),
            ("javascript:console.log('tabs.update execute javascript')", True),
            (DATA_URL_PAGE, True),
        ):
            self.check_tabs_update_url('about:blank', tabs_update_url, is_error_expected)
