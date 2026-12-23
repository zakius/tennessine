// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// ExtensionHomepage.java: the home page that an extension sets in
// prefs::kHomePage (SettingsOverridesAPI), and dubna's firefox_home_page.h, the
// one that Firefox add-ons read.

#include <string>

#include "base/android/jni_android.h"
#include "base/android/jni_string.h"
#include "chrome/browser/extensions/api/preference/firefox_home_page.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/common/pref_names.h"
#include "components/prefs/pref_service.h"
#include "url/gurl.h"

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

namespace extensions {

GURL AndroidHomePage() {
  return GURL(extension_homepage::Java_ExtensionHomepage_getHomeButtonPage(
      base::android::AttachCurrentThread()));
}

}  // namespace extensions

DEFINE_JNI(ExtensionHomepage)
