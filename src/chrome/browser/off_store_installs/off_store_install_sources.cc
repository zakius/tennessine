// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "chrome/browser/off_store_installs/off_store_install_sources.h"

#include <optional>

#include "components/download/public/common/download_item.h"
#include "extensions/common/constants.h"
#include "url/gurl.h"
#include "url/origin.h"
#include "url/url_constants.h"

namespace off_store_installs {

namespace {

// Where the stores' .crx downloads start: Opera's "Add to Opera" link
// (addons.opera.com/extensions/download/<name>/) and Edge's package URL
// (edge.microsoft.com/extensionwebstorebase/v1/crx). Both redirect to a CDN.
constexpr const char* kStoreHosts[] = {"addons.opera.com",
                                       "edge.microsoft.com"};

// Edge's CDN, which its package URL redirects to over plain http, such as
// http://msedgeextensions.f.tlu.dl.delivery.mp.microsoft.com/
// filestreamingservice/files/<file>. HTTPS-First mode stops the redirect, and
// its "Continue to site" starts the download again from here.
bool IsEdgeCdnPackage(const GURL& url) {
  return url.SchemeIsHTTPOrHTTPS() &&
         url.host().starts_with("msedgeextensions.") &&
         url.DomainIs("delivery.mp.microsoft.com") &&
         url.path().starts_with("/filestreamingservice/files/");
}

}  // namespace

bool IsOffStoreInstallSource(const download::DownloadItem& item) {
  const std::optional<url::Origin>& initiator = item.GetRequestInitiator();
  if (initiator && initiator->scheme() == extensions::kExtensionScheme) {
    return true;
  }
  const GURL& url = item.GetOriginalUrl();
  if (IsEdgeCdnPackage(url)) {
    return true;
  }
  if (!url.SchemeIs(url::kHttpsScheme)) {
    return false;
  }
  for (const char* host : kStoreHosts) {
    if (url.host() == host) {
      return true;
    }
  }
  return false;
}

}  // namespace off_store_installs
