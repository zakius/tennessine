// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "chrome/renderer/edge_add_ons/edge_add_ons_get_button.h"

#include <string>

#include "base/strings/strcat.h"
#include "base/strings/utf_string_conversions.h"
#include "base/version_info/version_info.h"
#include "content/public/renderer/render_frame.h"
#include "third_party/blink/public/web/web_document.h"
#include "third_party/blink/public/web/web_local_frame.h"
#include "url/gurl.h"
#include "url/url_constants.h"

namespace edge_add_ons {

namespace {

// Edge's store installs with webstorePrivate.beginInstallWithManifest3(), then
// completeInstall(); it asks isInIncognitoMode() first. Callbacks run after
// the call returns, as the real API's do. completeInstall() calls none: the
// store's reads chrome.runtime.lastError, which a page has no chrome.runtime
// for, and the install happens outside the page anyway. A function of Edge's
// major version, so that it adds no global to the page.
constexpr char kScript[] = R"((version) => {
  const brands =
      Object.getOwnPropertyDescriptor(NavigatorUAData.prototype, 'brands').get;
  Object.defineProperty(NavigatorUAData.prototype, 'brands', {
    get() {
      return [...brands.call(this), {brand: 'Microsoft Edge', version}];
    },
  });
  const later = (callback, ...results) => {
    if (callback) setTimeout(() => callback(...results));
  };
  window.chrome = window.chrome || {};
  chrome.webstorePrivate = {
    beginInstallWithManifest3: (details, callback) => later(callback, ''),
    completeInstall: (id) => {
      location.href =
          'https://edge.microsoft.com/extensionwebstorebase/v1/crx' +
          '?response=redirect&x=id%3D' + encodeURIComponent(id) +
          '%26installsource%3Dondemand%26uc';
    },
    isInIncognitoMode: (callback) => later(callback, false),
  };
})";

}  // namespace

void MaybeEnableGetButton(content::RenderFrame* render_frame) {
  if (!render_frame->IsMainFrame()) {
    return;
  }
  const GURL url(render_frame->GetWebFrame()->GetDocument().Url());
  if (!url.SchemeIs(url::kHttpsScheme) ||
      url.host() != "microsoftedge.microsoft.com" ||
      !url.path().starts_with("/addons/")) {
    return;
  }
  render_frame->ExecuteJavaScript(base::UTF8ToUTF16(base::StrCat(
      {"(", kScript, ")('", version_info::GetMajorVersionNumber(), "');"})));
}

}  // namespace edge_add_ons
