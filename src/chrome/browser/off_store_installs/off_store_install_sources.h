// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_OFF_STORE_INSTALLS_OFF_STORE_INSTALL_SOURCES_H_
#define CHROME_BROWSER_OFF_STORE_INSTALLS_OFF_STORE_INSTALL_SOURCES_H_

namespace download {
class DownloadItem;
}

namespace off_store_installs {

// Whether a downloaded .crx may install without the Chrome Web Store's
// signature (download_crx_util::OffStoreInstallAllowedByPrefs()): one that
// an extension downloads, such as an extension installer's, one whose
// download starts over https at Opera's or Edge's add-on store and ends at
// that store's CDN, and one from Edge's CDN, which serves plain http. The
// install prompt still asks the user, as for the Chrome Web Store.
bool IsOffStoreInstallSource(const download::DownloadItem& item);

// Whether an extension started the download with chrome.downloads.download(),
// which takes the "downloads" permission.
bool IsStartedByExtension(const download::DownloadItem& item);

}  // namespace off_store_installs

#endif  // CHROME_BROWSER_OFF_STORE_INSTALLS_OFF_STORE_INSTALL_SOURCES_H_
