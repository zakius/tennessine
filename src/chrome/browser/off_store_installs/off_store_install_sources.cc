// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "chrome/browser/off_store_installs/off_store_install_sources.h"

#include <optional>
#include <string_view>

#include "components/download/public/common/download_item.h"
#include "extensions/common/constants.h"
#include "url/gurl.h"
#include "url/origin.h"
#include "url/url_constants.h"

namespace off_store_installs {

namespace {

bool IsHttpsHost(const GURL& url, std::string_view host) {
  return url.SchemeIs(url::kHttpsScheme) && url.host() == host;
}

// Edge's CDN, which serves plain http only, such as
// http://msedgeextensions.f.tlu.dl.delivery.mp.microsoft.com/
// filestreamingservice/files/<file>.
bool IsEdgeCdnPackage(const GURL& url) {
  return url.SchemeIsHTTPOrHTTPS() &&
         url.host().starts_with("msedgeextensions.") &&
         url.DomainIs("delivery.mp.microsoft.com") &&
         url.path().starts_with("/filestreamingservice/files/");
}

}  // namespace

bool IsStartedByExtension(const download::DownloadItem& item) {
  const std::optional<url::Origin>& initiator = item.GetRequestInitiator();
  return initiator && initiator->scheme() == extensions::kExtensionScheme;
}

bool IsOffStoreInstallSource(const download::DownloadItem& item) {
  if (IsStartedByExtension(item)) {
    return true;
  }
  // A store's download starts at the store and ends at its CDN: Opera's "Add
  // to Opera" link (addons.opera.com/extensions/download/<name>/) and Edge's
  // package URL (edge.microsoft.com/extensionwebstorebase/v1/crx) redirect
  // there.
  const GURL& start = item.GetOriginalUrl();
  const GURL& end = item.GetURL();
  if (IsHttpsHost(start, "addons.opera.com")) {
    return IsHttpsHost(end, "addons-extensions.operacdn.com");
  }
  if (IsHttpsHost(start, "edge.microsoft.com")) {
    return IsEdgeCdnPackage(end);
  }
  // HTTPS-First mode stops the redirect to Edge's CDN, and its "Continue to
  // site" starts the download again from the CDN.
  return IsEdgeCdnPackage(start);
}

}  // namespace off_store_installs
