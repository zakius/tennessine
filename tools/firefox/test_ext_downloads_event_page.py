"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_downloads_event_page.html.

The add-on's code is Firefox's, as it is. Firefox's test runs in an app that
can't download, so it makes the change of a download up (DownloadTracker); here
the test's page downloads a file. terminateBackground() is the event page
stopping when idle, quicker with EVENT_PAGE_ARGS. useAddonManager "permanent"
has no equal here, and the test never restarts the browser.

Left out: assertPersistentListeners(), which reads Gecko's primed listeners."""

import uuid

from extension_test_utils import EVENT_PAGE_ARGS, JS, FirefoxTest
from screenshots import shell

# A new name each time: Android asks before it downloads a file again.
FILE = f'firefox-test-{uuid.uuid4().hex}.gif'


def download(request):
    request.send_response(200)
    request.send_header('Content-Type', 'image/gif')
    request.send_header('Content-Disposition', f'attachment; filename="{FILE}"')
    request.send_header('Content-Length', '5')
    request.end_headers()
    request.wfile.write(b'GIF89')


class DownloadsEventPageTest(FirefoxTest):
    browser_args = EVENT_PAGE_ARGS
    routes = {'/download': download}

    def test_01_downloads_event_page(self):
        # Through MediaStore, which has a row for each download.
        self.addCleanup(shell, 'content delete --uri content://media/external/downloads'
                               f""" --where "_display_name='{FILE}'" """)
        extension = self.load_extension(
            manifest={
                'browser_specific_settings': {'gecko': {'id': 'eventpage@downloads'}},
                'permissions': ['downloads'],
                'background': {'persistent': False},
            },
            background=JS(r'''function background() {
      browser.downloads.onChanged.addListener(() => {
        browser.test.sendMessage("onChanged");
        browser.test.notifyPass("downloads-events");
      });
      browser.test.sendMessage("ready");
    }'''))

        extension.startup()
        # Wait for event page to be started
        extension.await_message('ready')

        # Terminate event page
        extension.terminate_background()

        self.home_page('location.href = "/download"')

        # Triggered download change, expecting downloads.onChanged event
        extension.await_message('ready')
        extension.await_message('onChanged')
        extension.await_finish('downloads-events')

        # A real download changes more than once, so "onChanged" can come again.
        extension.unload(check=False)
