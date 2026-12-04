// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "extensions/browser/api/storage/ublock_managed_storage.h"

#include <optional>

#include "base/strings/strcat.h"
#include "components/browser_traffic/browser_traffic.h"
#include "components/helium_services/helium_services_helpers.h"
#include "components/prefs/pref_service.h"
#include "url/gurl.h"

namespace extensions {
namespace {

constexpr browser_traffic::Row kRow = browser_traffic::Row::kContentBlocker;

// The catalog of lists through the server, or nothing for a direct row.
std::optional<std::string> AssetsLocation(const PrefService& local_state) {
  if (browser_traffic::GetRoute(local_state, kRow) !=
      browser_traffic::Route::kProxy) {
    return std::nullopt;
  }
  std::optional<GURL> url =
      browser_traffic::GetProxyURL(local_state, kRow, "ubo/assets.json");
  return url ? url->spec() : helium::GetDummyURL().spec();
}

}  // namespace

std::string UBlockManagedState() {
  const PrefService* local_state = browser_traffic::GetLocalState();
  if (!local_state) {
    return std::string();
  }
  return base::StrCat(
      {AssetsLocation(*local_state).value_or("direct"),
       browser_traffic::FetchesAutomatically(*local_state, kRow)
           ? " automatic"
           : " on request"});
}

void AddUBlockManagedStorage(std::string_view extension_id,
                             StorageAreaNamespace area,
                             base::DictValue& data) {
  const PrefService* local_state = browser_traffic::GetLocalState();
  if (extension_id != kUBlockId || !local_state) {
    return;
  }
  if (area == StorageAreaNamespace::kLocal) {
    data.Remove("cachedManagedStorage");
    return;
  }
  if (area != StorageAreaNamespace::kManaged) {
    return;
  }
  base::DictValue* admin_settings = data.EnsureDict("adminSettings");
  if (std::optional<std::string> location = AssetsLocation(*local_state)) {
    admin_settings->Set("assetsBootstrapLocation", *location);
  }
  admin_settings->EnsureDict("userSettings")
      ->Set("autoUpdate",
            browser_traffic::FetchesAutomatically(*local_state, kRow));
}

}  // namespace extensions
