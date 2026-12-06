// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_RENDERER_EDGE_ADD_ONS_EDGE_ADD_ONS_GET_BUTTON_H_
#define CHROME_RENDERER_EDGE_ADD_ONS_EDGE_ADD_ONS_GET_BUTTON_H_

namespace content {
class RenderFrame;
}

namespace edge_add_ons {

// Edge's add-on store (microsoftedge.microsoft.com/addons) turns its "Get"
// button on in Edge alone: where navigator.userAgentData has a "Microsoft
// Edge" brand and the page has chrome.webstorePrivate, which it installs
// through. On the store's pages, before their own scripts run, this adds the
// brand and the three webstorePrivate functions that the button calls. They
// open the extension's package URL, whose .crx installs after the usual prompt
// (src/chrome/browser/off_store_installs). Nothing on other pages.
void MaybeEnableGetButton(content::RenderFrame* render_frame);

}  // namespace edge_add_ons

#endif  // CHROME_RENDERER_EDGE_ADD_ONS_EDGE_ADD_ONS_GET_BUTTON_H_
