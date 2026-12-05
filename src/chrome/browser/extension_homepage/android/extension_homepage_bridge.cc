// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// ExtensionHomepage.java: the home page that an extension sets in
// prefs::kHomePage (SettingsOverridesAPI).

#include <string>

#include "base/android/jni_string.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/common/pref_names.h"
#include "components/prefs/pref_service.h"

// Must come after all headers that specialize FromJniType() / ToJniType().
#include "chrome/android/chrome_jni_headers/ExtensionHomepage_jni.h"

namespace extension_homepage {

static std::string JNI_ExtensionHomepage_GetHomepage(JNIEnv* env,
                                                     Profile* profile) {
  const PrefService::Preference* home_page =
      profile->GetPrefs()->FindPreference(prefs::kHomePage);
  if (!home_page->IsExtensionControlled()) {
    return std::string();
  }
  return home_page->GetValue()->GetString();
}

}  // namespace extension_homepage

DEFINE_JNI(ExtensionHomepage)
