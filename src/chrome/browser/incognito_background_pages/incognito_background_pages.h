// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_INCOGNITO_BACKGROUND_PAGES_INCOGNITO_BACKGROUND_PAGES_H_
#define CHROME_BROWSER_INCOGNITO_BACKGROUND_PAGES_INCOGNITO_BACKGROUND_PAGES_H_

namespace incognito_background_pages {

// Starts split mode extensions' background pages in the incognito profile when
// it is created, and closes them before it is destroyed. On desktop,
// ChromeProcessManagerDelegate does both, the first when an incognito window
// opens; Android builds no ProcessManagerDelegate, and its incognito tabs have
// no window of their own. Call once, with g_browser_process set.
void Start();

}  // namespace incognito_background_pages

#endif  // CHROME_BROWSER_INCOGNITO_BACKGROUND_PAGES_INCOGNITO_BACKGROUND_PAGES_H_
