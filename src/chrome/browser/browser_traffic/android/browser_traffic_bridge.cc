// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// BrowserTrafficBridge.java: browser traffic's settings in Local State
// (components/browser_traffic) for Settings > Browser traffic and setup, and
// the strings of both pages, which are dubna's.

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "base/android/callback_android.h"
#include "base/android/jni_array.h"
#include "base/android/jni_string.h"
#include "base/check_op.h"
#include "base/functional/callback.h"
#include "base/notreached.h"
#include "base/time/time.h"
#include "chrome/browser/browser_process.h"
#include "chrome/browser/browser_traffic/browser_traffic_monitor.h"
#include "chrome/browser/profiles/profile.h"
#include "chrome/browser/ublock/ublock_service.h"
#include "chrome/grit/oganesson_strings_map.h"
#include "components/browser_traffic/browser_traffic.h"
#include "components/prefs/pref_service.h"
#include "ui/base/l10n/l10n_util.h"
#include "url/gurl.h"

// Must come after all headers that specialize FromJniType() / ToJniType().
#include "chrome/android/chrome_jni_headers/BrowserTrafficBridge_jni.h"

namespace browser_traffic {
namespace {

PrefService& LocalState() {
  return *g_browser_process->local_state();
}

// BrowserTrafficBridge's row numbers are Row's values.
Row ToRow(int32_t row) {
  CHECK_GE(row, 0);
  CHECK_LT(static_cast<size_t>(row), std::size(kAllRows));
  return static_cast<Row>(row);
}

}  // namespace

static int32_t JNI_BrowserTrafficBridge_GetPreset(JNIEnv* env) {
  return static_cast<int32_t>(GetPreset(LocalState(), ShownRows()));
}

static void JNI_BrowserTrafficBridge_ApplyPreset(JNIEnv* env, int32_t preset) {
  CHECK_GE(preset, 0);
  CHECK_LE(preset, static_cast<int32_t>(Preset::kShutIn));
  ApplyPreset(LocalState(), static_cast<Preset>(preset), ShownRows());
}

static std::vector<int32_t> JNI_BrowserTrafficBridge_GetShownRows(JNIEnv* env) {
  std::vector<int32_t> rows;
  for (Row row : ShownRows()) {
    rows.push_back(static_cast<int32_t>(row));
  }
  return rows;
}

static bool JNI_BrowserTrafficBridge_IsAutomatic(JNIEnv* env, int32_t row) {
  return GetDownload(LocalState(), ToRow(row)) == Download::kAutomatic;
}

static void JNI_BrowserTrafficBridge_SetAutomatic(JNIEnv* env,
                                                  int32_t row,
                                                  bool automatic) {
  SetDownload(LocalState(), ToRow(row),
              automatic ? Download::kAutomatic : Download::kOnRequest);
}

static bool JNI_BrowserTrafficBridge_CanProxy(JNIEnv* env, int32_t row) {
  return HasRoute(ToRow(row), Route::kDirect) &&
         HasRoute(ToRow(row), Route::kProxy);
}

static bool JNI_BrowserTrafficBridge_IsProxied(JNIEnv* env, int32_t row) {
  return GetRoute(LocalState(), ToRow(row)) == Route::kProxy;
}

static void JNI_BrowserTrafficBridge_SetProxied(JNIEnv* env,
                                                int32_t row,
                                                bool proxied) {
  SetRoute(LocalState(), ToRow(row), proxied ? Route::kProxy : Route::kDirect);
}

static bool JNI_BrowserTrafficBridge_IsIdle(JNIEnv* env, int32_t row) {
  return IsIdle(LocalState(), ToRow(row));
}

static std::string JNI_BrowserTrafficBridge_GetServer(JNIEnv* env) {
  std::optional<GURL> server = GetServer(LocalState());
  return server ? server->spec() : std::string();
}

// Empty clears the server. Anything else must be a valid server, or nothing
// changes.
static bool JNI_BrowserTrafficBridge_SetServer(JNIEnv* env,
                                               const std::string& url) {
  std::optional<GURL> server = ParseServer(url);
  if (!url.empty() && !server) {
    return false;
  }
  SetServer(LocalState(), server ? server->spec() : std::string());
  return true;
}

static bool JNI_BrowserTrafficBridge_IsHealthCheckPeriodic(JNIEnv* env) {
  return GetHealthCheck(LocalState()) == HealthCheck::kPeriodically;
}

static void JNI_BrowserTrafficBridge_SetHealthCheckPeriodic(JNIEnv* env,
                                                            bool periodic) {
  SetHealthCheck(LocalState(), periodic ? HealthCheck::kPeriodically
                                        : HealthCheck::kOnRequest);
}

static void JNI_BrowserTrafficBridge_CheckServer(
    JNIEnv* env,
    base::OnceCallback<void(bool)> callback) {
  std::optional<GURL> server = GetServer(LocalState());
  if (!server) {
    std::move(callback).Run(false);
    return;
  }
  CheckServer(*server, std::move(callback));
}

static void JNI_BrowserTrafficBridge_UpdateCertificatesNow(
    JNIEnv* env,
    base::OnceCallback<void(bool)> callback) {
  UpdateComponentsNow(Row::kCertificates, std::move(callback));
}

static void JNI_BrowserTrafficBridge_UpdateContentBlockerListsNow(
    JNIEnv* env,
    Profile* profile) {
  ublock::RequestListsUpdate(profile);
}

static bool JNI_BrowserTrafficBridge_IsContentBlockerOn(JNIEnv* env,
                                                       Profile* profile) {
  return ublock::IsOn(profile);
}

static bool JNI_BrowserTrafficBridge_IsSetupFinished(JNIEnv* env) {
  return SetupFinished(LocalState());
}

static void JNI_BrowserTrafficBridge_FinishSetup(JNIEnv* env) {
  FinishSetup(LocalState());
}

static int64_t JNI_BrowserTrafficBridge_GetCertificatesUpdated(JNIEnv* env) {
  const base::Time updated = GetCertificatesUpdated(LocalState());
  return updated.is_null() ? 0 : updated.InMillisecondsSinceUnixEpoch();
}

static bool JNI_BrowserTrafficBridge_CertificatesStale(JNIEnv* env) {
  return CertificatesStale(LocalState(), base::Time::Now());
}

// Java can't include grit's header: it names a string, and the map from
// oganesson_strings.grd has its ID.
static std::u16string JNI_BrowserTrafficBridge_GetString(
    JNIEnv* env,
    const std::string& name,
    const std::vector<std::u16string>& args) {
  for (const webui::ResourcePath& string : kOganessonStrings) {
    if (name == string.path) {
      return l10n_util::GetStringFUTF16(string.id, args, nullptr);
    }
  }
  NOTREACHED() << name;
}

}  // namespace browser_traffic

DEFINE_JNI(BrowserTrafficBridge)
