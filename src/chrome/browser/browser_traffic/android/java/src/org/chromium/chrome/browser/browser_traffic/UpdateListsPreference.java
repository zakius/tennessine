// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.browser_traffic;

import android.content.Context;

import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;

/**
 * "Update uBlock Origin's filter lists", for Settings > Browser traffic and setup: uBlock Origin
 * updates its lists once, the way the content-blocker row routes them, whatever its Download
 * setting. uBO can be turned off, not removed: while it is off, or the row is idle, the button
 * waits.
 */
@NullMarked
public final class UpdateListsPreference extends ChromeBasePreference {
    private final Profile mProfile;
    private boolean mRequested;

    public UpdateListsPreference(Context context, Profile profile) {
        super(context);
        mProfile = profile;
        setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_UPDATE_FILTER_LISTS"));
        setOnPreferenceClickListener(
                pref -> {
                    BrowserTrafficBridgeJni.get().updateContentBlockerListsNow(mProfile);
                    mRequested = true;
                    refresh();
                    return true;
                });
        refresh();
    }

    /** Shows whether uBO can update its lists now: it may have been turned on or off since. */
    public void refresh() {
        boolean on = BrowserTrafficBridgeJni.get().isContentBlockerOn(mProfile);
        boolean idle = BrowserTrafficBridgeJni.get().isIdle(BrowserTrafficBridge.CONTENT_BLOCKER);
        setEnabled(on && !idle);
        if (!on) {
            setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_BLOCKER_OFF"));
        } else if (idle) {
            setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_IDLE"));
        } else if (mRequested) {
            setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_UPDATE_REQUESTED"));
        } else {
            setSummary(null);
        }
    }
}
