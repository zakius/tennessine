"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_tabs_events.html.

The add-ons' code is Firefox's, as it is. terminateBackground() is the event
page stopping when idle, quicker with EVENT_PAGE_ARGS.

Left out: assertPersistentListeners(), which reads Gecko's primed listeners;
and testTabActivationEvent, which Firefox skips on Android too (bug
1565536)."""

from extension_test_utils import EVENT_PAGE_ARGS, JS, FirefoxTest


class TabsEventsTest(FirefoxTest):
    browser_args = EVENT_PAGE_ARGS

    def check_events(self, background):
        extension = self.load_extension(
            manifest={
                'permissions': ['tabs'],
            },
            background=JS(background))

        extension.startup()
        extension.await_finish('tabs-events')
        extension.unload()

    def test_01_testTabEvents(self):
        self.check_events(r'''async function background() {
    const events = [];
    let eventPromise;
    const checkEvents = () => {
      if (eventPromise && events.length >= eventPromise.names.length) {
        eventPromise.resolve();
      }
    };

    browser.tabs.onCreated.addListener(tab => {
      events.push({type: "onCreated", tab});
      checkEvents();
    });

    browser.tabs.onAttached.addListener((tabId, info) => {
      events.push(Object.assign({type: "onAttached", tabId}, info));
      checkEvents();
    });

    browser.tabs.onDetached.addListener((tabId, info) => {
      events.push(Object.assign({type: "onDetached", tabId}, info));
      checkEvents();
    });

    browser.tabs.onRemoved.addListener((tabId, info) => {
      events.push(Object.assign({type: "onRemoved", tabId}, info));
      checkEvents();
    });

    browser.tabs.onMoved.addListener((tabId, info) => {
      events.push(Object.assign({type: "onMoved", tabId}, info));
      checkEvents();
    });

    async function expectEvents(names) {
      browser.test.log(`Expecting events: ${names.join(", ")}`);

      await new Promise(resolve => {
        eventPromise = {names, resolve};
        checkEvents();
      });

      browser.test.assertEq(names.length, events.length, "Got expected number of events");
      for (const [i, name] of names.entries()) {
        browser.test.assertEq(name, i in events && events[i].type,
                              `Got expected ${name} event`);
      }
      return events.splice(0);
    }

    try {
      browser.test.log("Create tab");
      const tab = await browser.tabs.create({url: "about:blank"});
      const oldIndex = tab.index;

      const [created] = await expectEvents(["onCreated"]);
      browser.test.assertEq(tab.id, created.tab.id, "Got expected tab ID");
      browser.test.assertEq(oldIndex, created.tab.index, "Got expected tab index");


      browser.test.log("Remove tab");
      await browser.tabs.remove(tab.id);
      const [removed] = await expectEvents(["onRemoved"]);

      browser.test.assertEq(tab.id, removed.tabId, "Expected removed tab ID");
      browser.test.assertEq(tab.windowId, removed.windowId, "Expected removed tab window ID");
      // Note: We want to test for the actual boolean value false here.
      browser.test.assertEq(false, removed.isWindowClosing, "Expected isWindowClosing value");

      browser.test.notifyPass("tabs-events");
    } catch (e) {
      browser.test.fail(`${e} :: ${e.stack}`);
      browser.test.notifyFail("tabs-events");
    }
  }''')

    def test_02_testTabRemovalEvent(self):
        self.check_events(r'''async function background() {
    function awaitLoad(tabId) {
      return new Promise(resolve => {
        browser.tabs.onUpdated.addListener(function listener(tabId_, changed) {
          if (tabId == tabId_ && changed.status == "complete") {
            browser.tabs.onUpdated.removeListener(listener);
            resolve();
          }
        });
      });
    }

    chrome.tabs.onRemoved.addListener((tabId) => {
      browser.test.log("Make sure the removed tab is not available in the tabs.query callback.");
      chrome.tabs.query({}, tabs => {
        for (const tab of tabs) {
          browser.test.assertTrue(tab.id != tabId, "Tab query should not include removed tabId");
        }
        browser.test.notifyPass("tabs-events");
      });
    });

    try {
      const url = "http://example.com/mochitest/mobile/shared/components/extensions/test/mochitest/context.html";
      const tab = await browser.tabs.create({url: url});
      await awaitLoad(tab.id);

      await browser.tabs.remove(tab.id);
    } catch (e) {
      browser.test.fail(`${e} :: ${e.stack}`);
      browser.test.notifyFail("tabs-events");
    }
  }''')

    def test_03_test_tabs_event_page(self):
        extension = self.load_extension(
            manifest={
                'browser_specific_settings': {'gecko': {'id': 'eventpage@tabs'}},
                'permissions': ['tabs'],
                'background': {'persistent': False},
            },
            background=JS(r'''function background() {
    const EVENTS = [
      "onActivated",
      "onRemoved",
      "onUpdated",
    ];
    browser.tabs.onCreated.addListener(() => {
      browser.test.sendMessage("onCreated");
    });
    for (const event of EVENTS) {
      browser.tabs[event].addListener(() => {
      });
    }
    browser.test.sendMessage("ready");
  }'''))

        extension.startup()
        # Wait for event page to be started
        extension.await_message('ready')

        # Terminate event page
        extension.terminate_background()

        # Wake up event page on a new tabs.onCreated event
        new_win = self.window_open()
        # Wait for event page to be restarted
        extension.await_message('ready')
        # Wait for the primed tabs.onCreated to be received by the event page
        extension.await_message('onCreated')

        extension.unload()
        new_win.close()
