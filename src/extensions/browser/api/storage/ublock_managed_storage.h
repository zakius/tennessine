// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_
#define EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_

#include <string>
#include <string_view>

#include "base/values.h"
#include "extensions/browser/api/storage/storage_area_namespace.h"

class PrefService;

namespace content {
class BrowserContext;
}

namespace extensions {

// A profile pref: the time, in milliseconds since the epoch, of the last
// request to update uBO's lists (chrome/browser/ublock/ublock_service.h), 0
// for none. uBO updates them once for each new value.
inline constexpr char kUBlockListsUpdateRequestPref[] =
    "tennessine.ublock.lists_update_request";

// What uBlock Origin's managed storage holds for a profile with `prefs`, which
// uBO reads when it starts. Of browser traffic's content-blocker row
// (components/browser_traffic): through the server, its catalog of lists
// comes from there, or from Helium's placeholder, which fails, while no
// server is set; and uBO updates lists by itself only while the row is
// Automatic and not idle. And the last request to update the lists: while
// the row isn't, until there is one, the lists wait for it, and nothing goes
// to the server either.
std::string UBlockManagedState(const PrefService& prefs);

// Adds that to a read of `extension_id`'s storage `area`, when it is uBO's.
// uBO starts from the copy of its managed storage it kept at its last start
// (vAPI.adminStorage), which would bring a change a start late: its local
// storage loses that copy, so uBO reads the managed storage itself.
void AddUBlockManagedStorage(content::BrowserContext* context,
                             std::string_view extension_id,
                             StorageAreaNamespace area,
                             base::DictValue& data);

}  // namespace extensions

#endif  // EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_
