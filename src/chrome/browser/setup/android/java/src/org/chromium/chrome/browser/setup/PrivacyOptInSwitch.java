// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.setup;

import android.content.Context;
import android.util.AttributeSet;

import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.profiles.ProfileManager;
import org.chromium.components.browser_ui.settings.ChromeSwitchPreference;

/**
 * One of PrivacyOptIns as a switch, for setup and for Settings > Privacy and security, whose XML
 * names it by key (setup.patch): the three Chromium's Settings lacks.
 */
@NullMarked
public class PrivacyOptInSwitch extends ChromeSwitchPreference {
    private final int mOptIn;

    public PrivacyOptInSwitch(Context context, @Nullable AttributeSet attrs) {
        super(context, attrs);
        switch (getKey()) {
            case "global_privacy_control":
                mOptIn = PrivacyOptIns.GLOBAL_PRIVACY_CONTROL;
                break;
            case "outside_links_in_incognito":
                mOptIn = PrivacyOptIns.OUTSIDE_LINKS_IN_INCOGNITO;
                break;
            default:
                mOptIn = PrivacyOptIns.HIDE_IP_FROM_WEBRTC;
        }
        init();
    }

    PrivacyOptInSwitch(Context context, int optIn) {
        super(context);
        mOptIn = optIn;
        init();
    }

    private void init() {
        setTitle(PrivacyOptIns.title(mOptIn));
        setSummary(PrivacyOptIns.summary(mOptIn));
        setPersistent(false);
        setOnPreferenceChangeListener(
                (pref, value) -> {
                    PrivacyOptIns.set(profile(), mOptIn, (Boolean) value);
                    return true;
                });
    }

    @Override
    public void onAttached() {
        super.onAttached();
        setChecked(PrivacyOptIns.isOn(profile(), mOptIn));
    }

    private static Profile profile() {
        return ProfileManager.getLastUsedRegularProfile();
    }
}
