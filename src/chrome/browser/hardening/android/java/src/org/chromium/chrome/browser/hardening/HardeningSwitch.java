// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.hardening;

import android.content.Context;

import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.components.browser_ui.settings.ChromeSwitchPreference;

/** One hardening opt-in as a switch, for setup and Settings > Privacy and security > Hardening. */
@NullMarked
public class HardeningSwitch extends ChromeSwitchPreference {
    private final int mItem;
    private final Profile mProfile;

    /** `onChange` runs after each change, to show whether a restart waits. */
    public HardeningSwitch(Context context, int item, Profile profile, Runnable onChange) {
        super(context);
        mItem = item;
        mProfile = profile;
        setKey("hardening_" + item);
        setTitle(HardeningBridgeJni.get().getTitle(item));
        setSummary(HardeningBridgeJni.get().getDescription(item));
        setPersistent(false);
        setEnabled(HardeningBridgeJni.get().isAvailable(item));
        setOnPreferenceChangeListener(
                (pref, value) -> {
                    HardeningBridgeJni.get().setOn(mItem, (Boolean) value, mProfile);
                    onChange.run();
                    return true;
                });
    }

    @Override
    public void onAttached() {
        super.onAttached();
        setChecked(HardeningBridgeJni.get().isOn(mItem, mProfile));
    }
}
