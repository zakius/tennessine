// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "chrome/browser/off_store_installs/opera_add_ons_user_agent.h"

#include <string>

#include "base/strings/strcat.h"
#include "base/strings/string_number_conversions.h"
#include "base/version_info/version_info.h"
#include "components/embedder_support/user_agent_utils.h"
#include "net/http/http_request_headers.h"
#include "services/network/public/cpp/resource_request.h"
#include "third_party/blink/public/common/loader/url_loader_throttle.h"
#include "url/gurl.h"

namespace off_store_installs {

namespace {

constexpr char kOperaAddOnsHost[] = "addons.opera.com";

class OperaAddOnsThrottle : public blink::URLLoaderThrottle {
 public:
  void WillStartRequest(network::ResourceRequest* request,
                        bool* defer) override {
    // The desktop site's platform (ContentUtils.setUserAgentOverride()).
    // Opera's major version runs 15 behind Chromium's: Opera 143 is on
    // Chromium 158.
    const std::string user_agent = base::StrCat(
        {embedder_support::BuildUserAgentFromOSAndProduct(
             "X11; Linux x86_64", embedder_support::GetProductAndVersion()),
         " OPR/",
         base::NumberToString(version_info::GetMajorVersionNumberAsInt() - 15),
         ".0.0.0"});
    request->headers.SetHeader(net::HttpRequestHeaders::kUserAgent,
                               user_agent);
  }
};

}  // namespace

std::unique_ptr<blink::URLLoaderThrottle> MaybeCreateOperaAddOnsThrottle(
    const network::ResourceRequest& request) {
  // http too: HTTPS-First mode's upgrade to https is a redirect, which keeps
  // the header.
  if (!request.url.SchemeIsHTTPOrHTTPS() ||
      request.url.host() != kOperaAddOnsHost) {
    return nullptr;
  }
  return std::make_unique<OperaAddOnsThrottle>();
}

}  // namespace off_store_installs
