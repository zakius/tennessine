// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_
#define EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_

#include <string>
#include <string_view>

#include "base/values.h"
#include "extensions/browser/api/storage/storage_area_namespace.h"

namespace extensions {

// The uBlock Origin that src/chrome/browser/ublock_installer installs.
inline constexpr char kUBlockId[] = "blockjmkbacgjkknlgpkjjiijinjdanf";

// What uBO's managed storage holds of browser traffic's content-blocker row
// (components/browser_traffic): through the server, its catalog of lists
// comes from there, or from Helium's placeholder, which fails, while no
// server is set; and uBO updates lists by itself only while the row is
// Automatic and not idle. uBO reads it when it starts.
std::string UBlockManagedState();

// Adds that to a read of `extension_id`'s storage `area`, when it is uBO's.
// uBO starts from the copy of its managed storage it kept at its last start
// (vAPI.adminStorage), which would bring a change a start late: its local
// storage loses that copy, so uBO reads the managed storage itself.
void AddUBlockManagedStorage(std::string_view extension_id,
                             StorageAreaNamespace area,
                             base::DictValue& data);

}  // namespace extensions

#endif  // EXTENSIONS_BROWSER_API_STORAGE_UBLOCK_MANAGED_STORAGE_H_
