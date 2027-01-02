"""Port of Firefox's
mobile/shared/components/extensions/test/mochitest/test_ext_all_apis.html,
with the toolkit/components/extensions/test/mochitest/test_ext_all_apis.js that
it runs.

The add-ons' code and the lists of APIs are Firefox's. What differs is as in
oganesson's port of the desktop test (tools/e2e/firefox/test_ext_all_apis.py),
which gives the reasons: lastError, which is null, is left out of the lists and
asked for by its name; Chromium's events also have hasListeners() and
dispatch(), and the port puts each event together again; Chromium's enum types
that Firefox lacks stay; and so do KEPT, the functions that Firefox lacks and an
add-on keeps (dubna's firefox_members.cc).

Left out: browser.test, which here is extension_test_utils.py's, and the
namespace experiments, Firefox's own experimental APIs."""

import re

from extension_test_utils import JS, FirefoxTest

DIR = '/tests/mobile/shared/components/extensions/test/mochitest'
# Firefox's file_sample.html.
SAMPLE = '''<!DOCTYPE HTML>

<html>
<head>
<meta charset="utf-8">
<title>file sample</title>
</head>
<body>

<div id="test">Sample text</div>

</body>
</html>'''

COMMON = '''
    extension.getURL extension.inIncognitoContext i18n.detectLanguage
    i18n.getAcceptLanguages i18n.getMessage i18n.getPreferredSystemLanguages
    i18n.getUILanguage runtime.OnInstalledReason runtime.OnRestartRequiredReason
    runtime.PlatformArch runtime.PlatformOs runtime.RequestUpdateCheckStatus
    runtime.getManifest runtime.connect runtime.getDocumentId runtime.getFrameId
    runtime.getURL runtime.getVersion runtime.id runtime.onConnect
    runtime.onMessage runtime.sendMessage
'''.split()

# The second list is the one of Firefox for Android's own file.
BACKGROUND = COMMON + '''
    contentScripts.register extension.ViewType extension.getBackgroundPage
    extension.getViews extension.isAllowedFileSchemeAccess
    extension.isAllowedIncognitoAccess extensionTypes.CSSOrigin
    extensionTypes.ExecutionWorld extensionTypes.ImageFormat
    extensionTypes.RunAt management.ExtensionDisabledReason
    management.ExtensionInstallType management.ExtensionType management.getSelf
    management.uninstallSelf permissions.getAll permissions.contains
    permissions.request permissions.remove permissions.onAdded
    permissions.onRemoved runtime.ContextType runtime.getBackgroundPage
    runtime.getBrowserInfo runtime.getContexts runtime.getPlatformInfo
    runtime.onConnectExternal runtime.onInstalled runtime.onMessageExternal
    runtime.onPerformanceWarning runtime.onStartup runtime.onSuspend
    runtime.onSuspendCanceled runtime.onUpdateAvailable runtime.openOptionsPage
    runtime.reload runtime.setUninstallURL runtime.OnPerformanceWarningCategory
    runtime.OnPerformanceWarningSeverity theme.getCurrent theme.onUpdated
    types.LevelOfControl types.SettingScope
'''.split() + '''
    tabs.MutedInfoReason tabs.SPLIT_VIEW_ID_NONE tabs.TAB_ID_NONE tabs.TabStatus
    tabs.WindowType tabs.ZoomSettingsMode tabs.ZoomSettingsScope tabs.connect
    tabs.create tabs.detectLanguage tabs.executeScript tabs.get tabs.getCurrent
    tabs.goBack tabs.goForward tabs.insertCSS tabs.onActivated tabs.onAttached
    tabs.onCreated tabs.onDetached tabs.onHighlighted tabs.onMoved
    tabs.onRemoved tabs.onReplaced tabs.onUpdated tabs.query tabs.reload
    tabs.remove tabs.removeCSS tabs.sendMessage tabs.update
'''.split()

# APIs that are exposed to MV2 by default, but not to MV3.
MV2_ONLY = '''
    extension.getURL contentScripts.register tabs.executeScript tabs.insertCSS
    tabs.removeCSS
'''.split()

KEPT = {'runtime.requestUpdateCheck', 'tabs.createSplit', 'tabs.unsplit'}
LAST_ERROR = {'runtime.lastError', 'extension.lastError'}

SEND_ALL_APIS = JS(r'''function sendAllApis() {
  function isEvent(key, val) {
    if (!/^on[A-Z]/.test(key)) {
      return false;
    }
    let eventKeys = [];
    for (let prop in val) {
      eventKeys.push(prop);
    }
    eventKeys = eventKeys.sort().join();
    return eventKeys === "addListener,hasListener,removeListener";
  }
  // Some items are removed from the namespaces in the lazy getters after the first get.  This
  // in one case, the events namespace, leaves a namespace that is empty.  Make sure we don't
  // consider those as a part of our testing.
  function isEmptyObject(val) {
    return val !== null && typeof val == "object" && !Object.keys(val).length;
  }
  function mayRecurse(key, val) {
    if (Object.keys(val).filter(k => !/^[A-Z\-0-9_]+$/.test(k)).length === 0) {
      // Don't recurse on constants and empty objects.
      return false;
    }
    return !isEvent(key, val);
  }

  let results = [];
  function diveDeeper(path, obj) {
    for (const [key, val] of Object.entries(obj)) {
      if (typeof val == "object" && val !== null && mayRecurse(key, val)) {
        diveDeeper(`${path}.${key}`, val);
      } else if (val !== undefined && !isEmptyObject(val)) {
        results.push(`${path}.${key}`);
      }
    }
  }
  diveDeeper("browser", browser);
  diveDeeper("chrome", chrome);
  browser.test.sendMessage("allApis", results.sort());
  browser.test.sendMessage("namespaces", browser === chrome);
}''')

EVENT_MEMBER = re.compile(
    r'(\.on[A-Z]\w*)\.(addListener|dispatch|hasListener|hasListeners|removeListener)$')
ENUM_TYPE = re.compile(r'\.[A-Z]\w*[a-z]\w*$')


class AllApisTest(FirefoxTest):
    routes = {f'{DIR}/file_sample.html': SAMPLE}

    def check_apis(self, extension, expected, kept, same_object, message):
        actual = {EVENT_MEMBER.sub(r'\1', path) for path in extension.await_message('allApis')}
        for name in ('browser', 'chrome'):
            found = {path.removeprefix(f'{name}.') for path in actual
                     if path.startswith(f'{name}.') and not path.startswith(f'{name}.test.')}
            self.is_(sorted(set(expected) - found), [], f"{message}: {name} lacks Firefox's")
            self.is_(sorted(path for path in found - set(expected) - kept - LAST_ERROR
                            if not ENUM_TYPE.search(path)), [],
                     f"{message}: {name} has more than Firefox's")
        self.is_(extension.await_message('namespaces'), same_object, 'namespaces are same object')

    def check_last_error(self, extension, extension_last_error):
        [background] = self.browser.add_on_pages(extension.slot.id)
        for name in ('browser', 'chrome'):
            self.is_(self.browser.evaluate(
                background, f'"lastError" in {name}.runtime && {name}.runtime.lastError'),
                None, f'{name}.runtime.lastError')
            self.is_(self.browser.evaluate(
                background, f'"lastError" in ({name}.extension ?? {{}})'),
                extension_last_error, f'{name}.extension.lastError')

    def test_01_enumerate_content_script_apis(self):
        extension = self.load_extension(
            manifest={'content_scripts': [{
                'matches': ['*://mochi.test/*/file_sample.html'],
                'js': ['contentscript.js'],
                'run_at': 'document_start',
            }]},
            files={'contentscript.js': JS(f'''function () {{
        {SEND_ALL_APIS}
        browser.test.sendMessage("lastErrors", [browser.runtime, browser.extension].map(
          api => "lastError" in api && api.lastError));
      }}''')})
        extension.startup()

        win = self.window_open(f'http://mochi.test:8888{DIR}/file_sample.html')
        self.check_apis(extension, COMMON, set(), True, 'content script APIs')
        self.is_(extension.await_message('lastErrors'), [None, None], 'lastError')
        win.close()
        extension.unload()

    def test_02_enumerate_background_script_apis(self):
        extension = self.load_extension(background=SEND_ALL_APIS)
        extension.startup()
        self.check_apis(extension, BACKGROUND, KEPT, False, 'background script APIs')
        self.check_last_error(extension, True)
        extension.unload()

    def test_03_enumerate_background_script_apis_mv3(self):
        extension = self.load_extension(
            background=SEND_ALL_APIS,
            manifest={
                'manifest_version': 3,

                # Features that expose APIs in MV2, but should not do anything with MV3.
                'browser_action': {},
                'user_scripts': {},
            })
        extension.startup()
        self.check_apis(extension, set(BACKGROUND) - set(MV2_ONLY), KEPT, True,
                        'background script APIs in MV3')
        self.check_last_error(extension, False)
        extension.unload()
