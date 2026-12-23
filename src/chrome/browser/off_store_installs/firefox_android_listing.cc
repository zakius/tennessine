// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// dubna's firefox_xpi_platform.h for tennessine: a .xpi installs when
// addons.mozilla.org (AMO) lists its add-on for Firefox for Android.

#include <stddef.h>

#include <memory>
#include <optional>
#include <string>
#include <utility>

#include "base/functional/bind.h"
#include "base/functional/callback.h"
#include "base/json/json_reader.h"
#include "base/memory/scoped_refptr.h"
#include "base/strings/escape.h"
#include "base/strings/strcat.h"
#include "base/time/time.h"
#include "base/values.h"
#include "chrome/browser/extensions/firefox_xpi_platform.h"
#include "chrome/grit/oganesson_strings.h"
#include "net/http/http_response_headers.h"
#include "net/http/http_status_code.h"
#include "net/traffic_annotation/network_traffic_annotation.h"
#include "services/network/public/cpp/resource_request.h"
#include "services/network/public/cpp/shared_url_loader_factory.h"
#include "services/network/public/cpp/simple_url_loader.h"
#include "services/network/public/mojom/fetch_api.mojom-shared.h"
#include "services/network/public/mojom/url_response_head.mojom.h"
#include "ui/base/l10n/l10n_util.h"
#include "url/gurl.h"

namespace extensions {

namespace {

// Multi-Account Containers. AMO lists it for desktop Firefox only, as Firefox
// for Android has no containers; tennessine has them.
constexpr char kMultiAccountContainers[] = "@testpilot-containers";

// The user waits for the install prompt meanwhile.
constexpr base::TimeDelta kTimeout = base::Seconds(10);

// AMO's answer has the add-on's description in every language: 140 KB for
// uBlock Origin.
constexpr size_t kMaxAnswerSize = 1024 * 1024;

constexpr net::NetworkTrafficAnnotationTag kTrafficAnnotation =
    net::DefineNetworkTrafficAnnotation("firefox_android_listing", R"(
        semantics {
          sender: "Firefox add-on install"
          description:
            "Asks addons.mozilla.org whether it lists a Firefox add-on for "
            "Firefox for Android. The browser installs only those."
          trigger: "The user installs a Firefox add-on from a .xpi file."
          data: "The add-on's ID."
          destination: OTHER
          destination_other: "Mozilla's add-on site, addons.mozilla.org."
        }
        policy {
          cookies_allowed: NO
          setting: "None: it happens only as the user installs an add-on."
          policy_exception_justification: "Not implemented."
        })");

enum class Listing {
  kAndroid,
  kDesktopOnly,
  kUnknown,
  kUnreachable,
};

Listing ReadListing(const network::mojom::URLResponseHead* head,
                    const std::optional<std::string>& body) {
  if (!head || !head->headers) {
    return Listing::kUnreachable;
  }
  const int status = head->headers->response_code();
  // AMO answers 401 for an add-on it signed for its developer to distribute,
  // such as Zotero's: it has no page there, so no list of what it runs on.
  if (status == net::HTTP_NOT_FOUND || status == net::HTTP_UNAUTHORIZED) {
    return Listing::kUnknown;
  }
  if (status != net::HTTP_OK || !body) {
    return Listing::kUnreachable;
  }
  std::optional<base::DictValue> add_on =
      base::JSONReader::ReadDict(*body, base::JSON_PARSE_RFC);
  const base::DictValue* compatibility =
      add_on ? add_on->FindDictByDottedPath("current_version.compatibility")
             : nullptr;
  if (!compatibility) {
    return Listing::kUnreachable;
  }
  return compatibility->FindDict("android") ? Listing::kAndroid
                                            : Listing::kDesktopOnly;
}

// The reason to refuse the add-on, or nothing. Where AMO doesn't say, the
// manifest does: gecko_android is how a developer declares Firefox for
// Android. When AMO can't be reached that holds too, so an add-on from a
// local file or another site still installs offline, and one that AMO would
// have refused gets in only if it claims to support Android.
std::optional<std::u16string> Refusal(Listing listing, bool has_gecko_android) {
  switch (listing) {
    case Listing::kAndroid:
      return std::nullopt;
    case Listing::kDesktopOnly:
      return l10n_util::GetStringUTF16(IDS_FIREFOX_XPI_NOT_LISTED_FOR_ANDROID);
    case Listing::kUnknown:
      if (has_gecko_android) {
        return std::nullopt;
      }
      return l10n_util::GetStringUTF16(IDS_FIREFOX_XPI_UNKNOWN_NOT_FOR_ANDROID);
    case Listing::kUnreachable:
      if (has_gecko_android) {
        return std::nullopt;
      }
      return l10n_util::GetStringUTF16(
          IDS_FIREFOX_XPI_ANDROID_LISTING_UNREACHABLE);
  }
}

void OnAnswer(std::unique_ptr<network::SimpleURLLoader> loader,
              bool has_gecko_android,
              base::OnceCallback<void(std::optional<std::u16string>)> callback,
              std::optional<std::string> body) {
  std::move(callback).Run(
      Refusal(ReadListing(loader->ResponseInfo(), body), has_gecko_android));
}

}  // namespace

void CheckXpiAllowed(
    scoped_refptr<network::SharedURLLoaderFactory> url_loader_factory,
    const std::string& gecko_id,
    bool has_gecko_android,
    base::OnceCallback<void(std::optional<std::u16string>)> callback) {
  if (gecko_id == kMultiAccountContainers) {
    std::move(callback).Run(std::nullopt);
    return;
  }
  // Part of an install that the user started, not a download the browser
  // makes by itself, so it has no row in browser traffic's settings.
  auto request = std::make_unique<network::ResourceRequest>();
  request->url =
      GURL(base::StrCat({"https://addons.mozilla.org/api/v5/addons/addon/",
                         base::EscapeAllExceptUnreserved(gecko_id), "/"}));
  request->credentials_mode = network::mojom::CredentialsMode::kOmit;
  std::unique_ptr<network::SimpleURLLoader> loader =
      network::SimpleURLLoader::Create(std::move(request), kTrafficAnnotation);
  loader->SetTimeoutDuration(kTimeout);
  network::SimpleURLLoader* raw_loader = loader.get();
  raw_loader->DownloadToString(
      url_loader_factory.get(),
      base::BindOnce(&OnAnswer, std::move(loader), has_gecko_android,
                     std::move(callback)),
      kMaxAnswerSize);
}

}  // namespace extensions
