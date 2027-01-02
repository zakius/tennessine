"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_options_ui.html.

The add-ons' code is Firefox's, as it is. Without open_in_tab, Firefox for
Android's app shows the options page in its add-ons screen; the tab that the
user is on stays as it is, which is what Firefox's second task checks."""

from extension_test_utils import JS, FirefoxTest

OPTIONS_HTML = '''<!DOCTYPE html>
        <html>
          <head>
            <meta charset="utf-8">
          </head>
          <body>
            <h1>Options page</h1>
            <script src="options.js"></script>
          </body>
        </html>'''
OPTIONS_SCRIPT = JS(r'''function optionsScript() {
    browser.test.sendMessage("options-page-loaded", window.location.href);
  }''')


class OptionsUiTest(FirefoxTest):

    def setUp(self):
        super().setUp()
        self.monitor = self.load_extension(
            manifest={'permissions': ['tabs']},
            background=JS(r'''function background() {
      // We cannot just rely on tabs.query({ active: true }) because closing
      // a tab is asynchronous, with a brief period between the tab being
      // closed and the new tab marked as active:
      // Test implementation: https://searchfox.org/firefox-main/rev/50abc35bf42ac7aede2b0a18f3cd10c266cc41d5/mobile/android/test_runner/src/main/java/org/mozilla/geckoview/test_runner/TestRunnerActivity.java#190,193
      // Non-test implementation also has similar setTabActive() call ordering.
      browser.tabs.onActivated.addListener(() => {
        browser.test.sendMessage("onActivated");
      });
      browser.test.onMessage.addListener(async msg => {
        browser.test.assertEq(msg, "querySelectedTabURL", "Querying tabs");
        // Not expecting multiple windows, so should have only one.
        let tabs = await browser.tabs.query({ active: true });
        browser.test.assertEq(tabs.length, 1, "Found one active tab");
        browser.test.sendMessage("querySelectedTabURL:result", tabs[0].url);
      });
    }'''))
        self.monitor.startup()

    def query_selected_tab_url(self):
        """The foreground tab's URL."""
        self.monitor.send_message('querySelectedTabURL')
        return self.monitor.await_message('querySelectedTabURL:result')

    def test_01_options_ui_open_in_tab(self):
        extension = self.load_extension(
            background=JS(r'''async function background() {
    browser.test.onMessage.addListener(msg => {
      if (msg === "runtime.openOptionsPage") {
        browser.runtime.openOptionsPage().then(() => {
          browser.test.sendMessage("openOptionsPage:resolved");
        });
      }
    });
  }'''),
            manifest={
                'browser_specific_settings': {'gecko': {'id': 'test-options-ui@mozilla.org'}},
                'name': 'Options UI open_in_tab Extension',
                'description': 'Longer addon description',
                'options_ui': {
                    'page': 'options.html',
                    'open_in_tab': True,
                },
            },
            files={'options.js': OPTIONS_SCRIPT, 'options.html': OPTIONS_HTML})

        initial_url = self.query_selected_tab_url()

        extension.startup()

        # Call runtime.openOptionsPage
        extension.send_message('runtime.openOptionsPage')
        extension.await_message('openOptionsPage:resolved')

        # Wait runtime.openOptionsPage to open the options in a new tab
        options_url = extension.await_message('options-page-loaded')
        self.monitor.await_message('onActivated')
        self.is_(self.query_selected_tab_url(), options_url,
                 'runtime.openOptionsPage has opened the expected extension page')

        extension.unload()

        # Awaiting onActivated ensures that the tab is really closed and
        # switched to a different tab.
        self.monitor.await_message('onActivated')

        self.is_(self.query_selected_tab_url(), initial_url,
                 'After extension unload, options page in new tab closes automatically')
        self.monitor.unload()

    def test_02_options_ui_open_in_tab_false(self):
        extension = self.load_extension(
            background=JS(r'''async function background() {
    // TestRunnerActivity does not override TabDelegate::onOpenOptionsPage, but
    // we won't get "runtime.openOptionsPage is not supported" either because
    // a TabDelegate is registered (with the default no-op onOpenOptionsPage):
    // https://searchfox.org/firefox-main/rev/8b3456fa29ad35f58da4cc0a1d182e039124ba5d/mobile/android/test_runner/src/main/java/org/mozilla/geckoview/test_runner/TestRunnerActivity.java#229
    try {
      await browser.runtime.openOptionsPage();
    } catch (e) {
      browser.test.fail(`Unexpected error: ${e}`);
    }
    browser.test.sendMessage("ready");
  }'''),
            manifest={
                'name': 'Options UI open_in_tab=false Extension',
                'options_ui': {
                    'page': 'options.html',
                },
            },
            files={'options.js': OPTIONS_SCRIPT, 'options.html': OPTIONS_HTML})

        initial_url = self.query_selected_tab_url()

        extension.startup()
        extension.await_message('ready')

        self.is_(self.query_selected_tab_url(), initial_url, 'Tab not changed')

        extension.unload()
        self.monitor.unload()
