"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_reload_bypass_cache.html.

The add-on's code is Firefox's, as it is. file_bypass_cache() is Firefox's
file_bypass_cache.sjs."""

from extension_test_utils import JS, FirefoxTest, answer

DIR = '/tests/mobile/shared/components/extensions/test/mochitest'


def file_bypass_cache(request):
    pragma, cache_control = request.headers.get('Pragma'), request.headers.get('Cache-Control')
    body = f'{pragma}:{cache_control}' if pragma and cache_control else ''
    answer(request, body, content_type='text/plain; charset=UTF-8')


class TabsReloadBypassCacheTest(FirefoxTest):
    routes = {f'{DIR}/file_bypass_cache.sjs': file_bypass_cache}

    def test_01_reload_bypass_cache(self):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs', '<all_urls>'],
            },
            background=JS(r'''async function background() {
      const BASE = "http://mochi.test:8888/tests/mobile/shared/components/extensions/test/mochitest/";
      const URL = BASE + "file_bypass_cache.sjs";

      let tabId = null;
      let loadPromise, resolveLoad;
      function resetLoad() {
        loadPromise = new Promise(resolve => {
          resolveLoad = resolve;
        });
      }
      function awaitLoad() {
        return loadPromise.then(() => {
          resetLoad();
        });
      }
      resetLoad();

      browser.tabs.onUpdated.addListener(function listener(
        tabId_,
        changed,
        tab
      ) {
        if (tabId == tabId_ && changed.status == "complete" && tab.url == URL) {
          resolveLoad();
        }
      });

      try {
        const tab = await browser.tabs.create({url: URL});
        tabId = tab.id;
        await awaitLoad();

        await browser.tabs.reload(tab.id, {bypassCache: false});
        await awaitLoad();

        let [textContent] = await browser.tabs.executeScript(tab.id, {code: "document.body.textContent"});
        browser.test.assertEq("", textContent, "`textContent` should be empty when bypassCache=false");

        await browser.tabs.reload(tab.id, {bypassCache: true});
        await awaitLoad();

        [textContent] = await browser.tabs.executeScript(tab.id, {code: "document.body.textContent"});

        const [pragma, cacheControl] = textContent.split(":");
        browser.test.assertEq("no-cache", pragma, "`pragma` should be set to `no-cache` when bypassCache is true");
        browser.test.assertEq("no-cache", cacheControl, "`cacheControl` should be set to `no-cache` when bypassCache is true");

        await browser.tabs.remove(tab.id);

        browser.test.notifyPass("tabs.reload_bypass_cache");
      } catch (error) {
        browser.test.fail(`${error} :: ${error.stack}`);
        browser.test.notifyFail("tabs.reload_bypass_cache");
      }
    }'''))

        extension.startup()
        extension.await_finish('tabs.reload_bypass_cache')
        extension.unload()
