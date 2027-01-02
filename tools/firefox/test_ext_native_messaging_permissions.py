"""Port of Firefox's
mobile/shared/components/extensions/test/xpcshell/test_ext_native_messaging_permissions.js.

The add-on's code is Firefox's, as it is. Firefox logs "Invalid extension
permission: ..." for each permission that an add-on can't have; here
chrome://extensions has the warnings, in Chromium's words, and each must name
its permission.

Left out: test_geckoViewAddons_missing and
test_nativeMessagingFromContent_missing, whose add-ons are privileged: only
Mozilla's own signature gives an add-on geckoViewAddons and
nativeMessagingFromContent, GeckoView's messages between an app and the add-ons
built into it."""

from extension_test_utils import JS, FirefoxTest

# dump() is Gecko's.
RUN_TEST = r'''async function runTest(testFn, completionMessage) {
    try {
      dump(`Running test before sending ${completionMessage}\n`);
      await testFn();
    } catch (e) {
      browser.test.fail(`Unexpected error: ${e}`);
    }
    browser.test.sendMessage(completionMessage);
  }'''.replace('dump(', 'console.log(')
TEST_SCRIPT = r'''function testScript() {
    browser.test.assertEq(
      browser.runtime.connectNative,
      undefined,
      "connectNative should not be available in unprivileged extensions"
    );
    browser.test.assertEq(
      browser.runtime.sendNativeMessage,
      undefined,
      "sendNativeMessage should not be available in unprivileged extensions"
    );
  }'''
PERMISSIONS = ['geckoViewAddons', 'nativeMessaging', 'nativeMessagingFromContent']


class NativeMessagingPermissionsTest(FirefoxTest):

    def test_01_nativeMessaging_unprivileged(self):
        extension = self.load_extension(
            background=JS(RUN_TEST, TEST_SCRIPT, '"background_done"'),
            manifest={
                'content_scripts': [{
                    'run_at': 'document_end',
                    'js': ['test.js'],
                    'matches': ['http://example.com/dummy'],
                }],
                'permissions': PERMISSIONS,
            },
            files={'test.js': JS(RUN_TEST, TEST_SCRIPT, '"content_done"')})

        extension.startup()
        extension.await_message('background_done')
        warnings = extension.install_warnings()

        page = self.window_open('http://example.com/dummy')
        extension.await_message('content_done')
        page.close()

        extension.unload()

        for permission in PERMISSIONS:
            self.check(any(f"'{permission}'" in warning for warning in warnings),
                       f'Invalid extension permission: {permission} - Actual: {warnings}')
