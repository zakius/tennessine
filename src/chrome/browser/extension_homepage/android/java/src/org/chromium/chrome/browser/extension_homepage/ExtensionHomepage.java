// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.extension_homepage;

import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;
import org.jni_zero.NativeMethods;

import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.profiles.ProfileManager;
import org.chromium.url.GURL;

/**
 * The home page that an extension sets (chrome_settings_overrides' homepage). SettingsOverridesAPI
 * puts it in the profile's prefs::kHomePage, which Android's home page doesn't read: its own setting
 * is in SharedPreferences. HomepageManager takes this one first, after enterprise policy's.
 */
@NullMarked
@JNINamespace("extension_homepage")
public final class ExtensionHomepage {
    private ExtensionHomepage() {}

    /** The extension's home page; empty when no extension sets one, or before native starts. */
    public static GURL get() {
        if (!ProfileManager.isInitialized()) return GURL.emptyGURL();
        Profile profile = ProfileManager.getLastUsedRegularProfile();
        return new GURL(ExtensionHomepageJni.get().getHomepage(profile));
    }

    @NativeMethods
    interface Natives {
        @JniType("std::string")
        String getHomepage(@JniType("Profile*") Profile profile);
    }
}
