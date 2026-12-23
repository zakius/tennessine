// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.extension_homepage;

import org.jni_zero.CalledByNative;
import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;
import org.jni_zero.NativeMethods;

import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.homepage.HomepageManager;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.profiles.ProfileManager;
import org.chromium.components.embedder_support.util.UrlUtilities;
import org.chromium.url.GURL;

/**
 * The home page that an extension sets (chrome_settings_overrides' homepage). SettingsOverridesAPI
 * puts it in the profile's prefs::kHomePage, which Android's home page doesn't read: its own setting
 * is in SharedPreferences. HomepageManager takes this one first, after enterprise policy's.
 *
 * <p>Also the home page that Firefox add-ons read (browserSettings.homepageOverride).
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

    /** The page that the Home button opens; empty when that is the new tab page. */
    @CalledByNative
    private static @JniType("std::string") String getHomeButtonPage() {
        GURL page = HomepageManager.getInstance().getHomepageGurl(/* isIncognito= */ false);
        return UrlUtilities.isNtpUrl(page) ? "" : page.getValidSpecOrEmpty();
    }

    @NativeMethods
    interface Natives {
        @JniType("std::string")
        String getHomepage(@JniType("Profile*") Profile profile);
    }
}
