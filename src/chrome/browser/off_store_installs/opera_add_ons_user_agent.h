// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_OFF_STORE_INSTALLS_OPERA_ADD_ONS_USER_AGENT_H_
#define CHROME_BROWSER_OFF_STORE_INSTALLS_OPERA_ADD_ONS_USER_AGENT_H_

#include <memory>

namespace blink {
class URLLoaderThrottle;
}

namespace network {
struct ResourceRequest;
}

namespace off_store_installs {

// Opera's add-on store (addons.opera.com) decides on its server, from the
// User-Agent header, whether the browser is a desktop Opera: only then does
// its page show "Add to Opera" and its download link send the .crx. The
// throttle gives the store's navigations the desktop site's user agent with
// Opera's OPR/ token; navigator.userAgent stays the browser's own. Null for
// any other URL.
std::unique_ptr<blink::URLLoaderThrottle> MaybeCreateOperaAddOnsThrottle(
    const network::ResourceRequest& request);

}  // namespace off_store_installs

#endif  // CHROME_BROWSER_OFF_STORE_INSTALLS_OPERA_ADD_ONS_USER_AGENT_H_
