// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include <string>

#include "base/android/jni_android.h"
#include "base/android/jni_string.h"
#include "chrome/browser/extensions/api/tabs/firefox_options_screen.h"
#include "ui/android/window_android.h"
#include "url/gurl.h"

// Must come after all headers that specialize FromJniType() / ToJniType().
#include "chrome/android/chrome_jni_headers/FirefoxOptionsScreen_jni.h"

namespace extensions {

bool StartFirefoxOptionsScreen(ui::WindowAndroid& window,
                               const std::string& add_on_name,
                               const GURL& url) {
  return Java_FirefoxOptionsScreen_show(base::android::AttachCurrentThread(),
                                        window.GetJavaObject(), add_on_name,
                                        url.spec());
}

}  // namespace extensions

DEFINE_JNI(FirefoxOptionsScreen)
