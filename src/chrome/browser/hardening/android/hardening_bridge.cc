// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// HardeningBridge.java: dubna's hardening opt-ins (chrome/browser/hardening)
// for setup and Settings > Privacy and security > Hardening.

#include <cstdint>
#include <string>
#include <vector>

#include "base/android/jni_array.h"
#include "base/android/jni_string.h"
#include "base/notreached.h"
#include "chrome/browser/hardening/hardening.h"
#include "chrome/browser/lifetime/application_lifetime.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/grit/oganesson_strings.h"
#include "ui/base/l10n/l10n_util.h"

// Must come after all headers that specialize FromJniType() / ToJniType().
#include "chrome/browser/hardening/android/jni_headers/HardeningBridge_jni.h"

namespace hardening {
namespace {

// HardeningBridge's item numbers are Item's values, one of the shown ones.
Item ToItem(int32_t id) {
  for (Item item : ShownItems()) {
    if (static_cast<int32_t>(item) == id) {
      return item;
    }
  }
  NOTREACHED();
}

}  // namespace

static std::vector<int32_t> JNI_HardeningBridge_GetShownItems(JNIEnv* env) {
  std::vector<int32_t> items;
  for (Item item : ShownItems()) {
    items.push_back(static_cast<int32_t>(item));
  }
  return items;
}

static std::u16string JNI_HardeningBridge_GetTitle(JNIEnv* env, int32_t item) {
  return Title(ToItem(item));
}

static std::u16string JNI_HardeningBridge_GetDescription(JNIEnv* env,
                                                         int32_t item) {
  return Description(ToItem(item));
}

static bool JNI_HardeningBridge_IsAvailable(JNIEnv* env, int32_t item) {
  return IsAvailable(ToItem(item));
}

static bool JNI_HardeningBridge_IsOn(JNIEnv* env,
                                     int32_t item,
                                     Profile* profile) {
  return IsOn(ToItem(item), profile);
}

static void JNI_HardeningBridge_SetOn(JNIEnv* env,
                                      int32_t item,
                                      bool on,
                                      Profile* profile) {
  SetOn(ToItem(item), on, profile);
}

static void JNI_HardeningBridge_SetAll(JNIEnv* env, bool on, Profile* profile) {
  SetAll(on, profile);
}

static bool JNI_HardeningBridge_AnyNeedsRestart(JNIEnv* env) {
  return AnyNeedsRestart();
}

static void JNI_HardeningBridge_Restart(JNIEnv* env) {
  chrome::AttemptRestart();
}

static std::u16string JNI_HardeningBridge_GetPageTitle(JNIEnv* env) {
  return l10n_util::GetStringUTF16(IDS_HARDENING_TITLE);
}

static std::u16string JNI_HardeningBridge_GetIntro(JNIEnv* env) {
  return l10n_util::GetStringUTF16(IDS_HARDENING_INTRO);
}

static std::u16string JNI_HardeningBridge_GetRestartPending(JNIEnv* env) {
  return l10n_util::GetStringUTF16(IDS_HARDENING_RESTART_PENDING);
}

static std::u16string JNI_HardeningBridge_GetRestart(JNIEnv* env) {
  return l10n_util::GetStringUTF16(IDS_HARDENING_RESTART);
}

}  // namespace hardening

DEFINE_JNI(HardeningBridge)
