// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.setup;

import static org.chromium.components.content_settings.PrefNames.COOKIE_CONTROLS_MODE;

import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.UserManager;
import android.provider.Browser;

import org.json.JSONException;
import org.json.JSONObject;

import org.chromium.base.AndroidInfo;
import org.chromium.base.CommandLine;
import org.chromium.base.ContextUtils;
import org.chromium.base.IntentUtils;
import org.chromium.base.version_info.VersionInfo;
import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.IntentHandler;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficBridge;
import org.chromium.chrome.browser.incognito.IncognitoUtils;
import org.chromium.chrome.browser.preferences.Pref;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.profiles.ProfileManager;
import org.chromium.chrome.browser.tab.TabLaunchType;
import org.chromium.components.content_settings.CookieControlsMode;
import org.chromium.components.embedder_support.util.UrlUtilities;
import org.chromium.components.policy.AppRestrictionsProvider;
import org.chromium.components.policy.PolicyCache;
import org.chromium.components.prefs.PrefService;
import org.chromium.components.user_prefs.UserPrefs;

/**
 * Setup's privacy opt-ins, which Settings > Privacy and security has too (PrivacyOptInSwitch), as
 * oganesson's. Use defaults resets them; Paranoid mode turns them all on. Third-party cookies are
 * blocked from the start, as in oganesson, from Helium's defaults (modify-default-prefs); the
 * others start off. WebRTC's local address stays at Chromium's default, as oganesson's does: here
 * a page sees it as a random .local name, and its real value only with camera or microphone
 * access. Hiding it leaves a page no candidate on the local network, so two tabs, or two devices
 * on one network, connect only through a public address or a relay, often not at all.
 */
@NullMarked
public final class PrivacyOptIns {
    public static final int BLOCK_THIRD_PARTY_COOKIES = 0;
    public static final int HIDE_IP_FROM_WEBRTC = 1;
    public static final int DO_NOT_TRACK = 2;
    public static final int GLOBAL_PRIVACY_CONTROL = 3;
    public static final int OUTSIDE_LINKS_IN_INCOGNITO = 4;
    public static final int COUNT = 5;

    // prefs::kWebRTCIPHandlingPolicy, and blink's kWebRTCIPHandling* values that show the local
    // address.
    private static final String WEBRTC_POLICY = "webrtc.ip_handling_policy";
    private static final String WEBRTC_SHOWN = "default";
    private static final String WEBRTC_SHOWN_TOO = "default_public_and_private_interfaces";
    private static final String WEBRTC_HIDDEN = "default_public_interface_only";

    // In the app's shared preferences, not the profile's: LaunchIntentDispatcher reads it before
    // the browser's native side may have started.
    private static final String OUTSIDE_LINKS_KEY = "tennessine.outside_links_in_incognito";
    // Marks forOutsideLink()'s intents for the tabbed activity (isOutsideLink()).
    private static final String EXTRA_OUTSIDE_LINK =
            "org.chromium.chrome.browser.setup.OUTSIDE_LINK";
    // The policy, and its value that turns incognito off (policy::IncognitoModeAvailability).
    private static final String INCOGNITO_POLICY = "IncognitoModeAvailability";
    private static final int INCOGNITO_DISABLED = 1;
    // policy::switches::kChromePolicy: policies as JSON, which a debug build of Android reads.
    private static final String POLICY_SWITCH = "policy";

    private PrivacyOptIns() {}

    static String title(int optIn) {
        switch (optIn) {
            case BLOCK_THIRD_PARTY_COOKIES:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_COOKIES");
            case HIDE_IP_FROM_WEBRTC:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_WEBRTC");
            case DO_NOT_TRACK:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_DO_NOT_TRACK");
            case GLOBAL_PRIVACY_CONTROL:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_GPC");
            default:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_OUTSIDE_LINKS");
        }
    }

    static String summary(int optIn) {
        switch (optIn) {
            case BLOCK_THIRD_PARTY_COOKIES:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_COOKIES_DESCRIPTION");
            case HIDE_IP_FROM_WEBRTC:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_WEBRTC_DESCRIPTION");
            case DO_NOT_TRACK:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_DO_NOT_TRACK_DESCRIPTION");
            case GLOBAL_PRIVACY_CONTROL:
                return BrowserTrafficBridge.string("IDS_PRIVACY_OPT_IN_GPC_DESCRIPTION");
            default:
                return BrowserTrafficBridge.string(
                        "IDS_PRIVACY_OPT_IN_OUTSIDE_LINKS_TAB_DESCRIPTION");
        }
    }

    static boolean isOn(Profile profile, int optIn) {
        PrefService prefs = UserPrefs.get(profile);
        switch (optIn) {
            case BLOCK_THIRD_PARTY_COOKIES:
                return prefs.getInteger(COOKIE_CONTROLS_MODE)
                        == CookieControlsMode.BLOCK_THIRD_PARTY;
            case HIDE_IP_FROM_WEBRTC:
                String policy = prefs.getString(WEBRTC_POLICY);
                return !policy.equals(WEBRTC_SHOWN) && !policy.equals(WEBRTC_SHOWN_TOO);
            case DO_NOT_TRACK:
                return prefs.getBoolean(Pref.ENABLE_DO_NOT_TRACK);
            case GLOBAL_PRIVACY_CONTROL:
                return prefs.getBoolean(Pref.HELIUM_GLOBAL_PRIVACY_CONTROL);
            default:
                return outsideLinksInIncognito();
        }
    }

    static void set(Profile profile, int optIn, boolean on) {
        PrefService prefs = UserPrefs.get(profile);
        switch (optIn) {
            case BLOCK_THIRD_PARTY_COOKIES:
                // Off is Chromium's default.
                prefs.setInteger(
                        COOKIE_CONTROLS_MODE,
                        on ? CookieControlsMode.BLOCK_THIRD_PARTY : CookieControlsMode.INCOGNITO_ONLY);
                break;
            case HIDE_IP_FROM_WEBRTC:
                prefs.setString(WEBRTC_POLICY, on ? WEBRTC_HIDDEN : WEBRTC_SHOWN);
                break;
            case DO_NOT_TRACK:
                prefs.setBoolean(Pref.ENABLE_DO_NOT_TRACK, on);
                break;
            case GLOBAL_PRIVACY_CONTROL:
                prefs.setBoolean(Pref.HELIUM_GLOBAL_PRIVACY_CONTROL, on);
                break;
            default:
                ContextUtils.getAppSharedPreferences()
                        .edit()
                        .putBoolean(OUTSIDE_LINKS_KEY, on)
                        .apply();
        }
    }

    /** Back to the browser's default. */
    static void reset(Profile profile, int optIn) {
        PrefService prefs = UserPrefs.get(profile);
        switch (optIn) {
            case BLOCK_THIRD_PARTY_COOKIES:
                prefs.clearPref(COOKIE_CONTROLS_MODE);
                break;
            case HIDE_IP_FROM_WEBRTC:
                prefs.clearPref(WEBRTC_POLICY);
                break;
            case DO_NOT_TRACK:
                prefs.clearPref(Pref.ENABLE_DO_NOT_TRACK);
                break;
            case GLOBAL_PRIVACY_CONTROL:
                prefs.clearPref(Pref.HELIUM_GLOBAL_PRIVACY_CONTROL);
                break;
            default:
                ContextUtils.getAppSharedPreferences().edit().remove(OUTSIDE_LINKS_KEY).apply();
        }
    }

    public static boolean outsideLinksInIncognito() {
        return ContextUtils.getAppSharedPreferences().getBoolean(OUTSIDE_LINKS_KEY, false);
    }

    /**
     * For LaunchIntentDispatcher: whether another app's links go to incognito, with the opt-in on
     * and no IncognitoModeAvailability policy that turns incognito off. The window the link opens
     * in is chosen before native code may run, and on a large screen an incognito window would
     * need the incognito profile, which the policy forbids. So the policy comes from where native
     * code will read it (incognitoOffNow()), else, before native code runs, from Chromium's policy
     * cache, as the last start left it.
     */
    public static boolean outsideLinksGoIncognito() {
        if (!outsideLinksInIncognito() || incognitoOffNow()) return false;
        PolicyCache cache = PolicyCache.get();
        if (cache.isReadable()) {
            Integer availability = cache.getIntValue(INCOGNITO_POLICY);
            return availability == null || availability != INCOGNITO_DISABLED;
        }
        return !ProfileManager.isInitialized()
                || IncognitoUtils.isIncognitoModeEnabled(ProfileManager.getLastUsedRegularProfile());
    }

    /**
     * Whether a policy turns incognito off now, in the sources native code reads it from at its
     * start: the app restrictions an administrator sets and, as Chromium's
     * CommandLinePolicyProvider reads it, the command line of a debug build of Android.
     */
    private static boolean incognitoOffNow() {
        Context context = ContextUtils.getApplicationContext();
        Bundle restrictions =
                AppRestrictionsProvider.getApplicationRestrictionsFromUserManager(
                        (UserManager) context.getSystemService(Context.USER_SERVICE),
                        context.getPackageName());
        Object value = restrictions == null ? null : restrictions.get(INCOGNITO_POLICY);
        // An administrator may set the number as an integer or as text.
        if (String.valueOf(value).equals(String.valueOf(INCOGNITO_DISABLED))) return true;
        String policies = CommandLine.getInstance().getSwitchValue(POLICY_SWITCH);
        if (policies == null
                || !AndroidInfo.isDebugAndroid()
                || VersionInfo.isStableBuild()
                || VersionInfo.isBetaBuild()) {
            return false;
        }
        try {
            return new JSONObject(policies).optInt(INCOGNITO_POLICY) == INCOGNITO_DISABLED;
        } catch (JSONException e) {
            return false;
        }
    }

    /**
     * For LaunchIntentDispatcher, with the opt-in on: what goes to the tabbed activity for {@code
     * link}, another app's intent that the browser opens. A web link goes as a new intent of the
     * browser's own, for a new incognito tab, which the tabbed activity opens only for the
     * browser's own intents. It has the link's address and nothing else of the other app's
     * intent, so being the browser's own lets it do nothing more. Its tab is one another app
     * opened, so Back closes it and goes back to that app. Anything else goes as {@code
     * forwarded}.
     */
    public static Intent forOutsideLink(Intent link, Intent forwarded) {
        // The address the tabbed activity would open: a googlechrome:// link's is the web link
        // it wraps.
        String url = IntentHandler.getUrlFromIntent(link);
        if (!Intent.ACTION_VIEW.equals(link.getAction())
                || url == null
                || !UrlUtilities.isHttpOrHttps(url)) {
            return forwarded;
        }
        Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        intent.setComponent(forwarded.getComponent());
        intent.putExtra(IntentHandler.EXTRA_OPEN_NEW_INCOGNITO_TAB, true);
        intent.putExtra(EXTRA_OUTSIDE_LINK, true);
        IntentHandler.setTabLaunchType(intent, TabLaunchType.FROM_EXTERNAL_APP);
        intent.putExtra(
                Browser.EXTRA_APPLICATION_ID,
                ContextUtils.getApplicationContext().getPackageName());
        IntentUtils.addTrustedIntentExtras(intent);
        return intent;
    }

    /**
     * For the tabbed activity (setup.patch): whether {@code intent} is a link from another app
     * that forOutsideLink() sent to incognito. While a policy that LaunchIntentDispatcher didn't
     * see turns incognito off, it opens in a regular tab instead.
     */
    public static boolean isOutsideLink(Intent intent) {
        return IntentUtils.safeGetBooleanExtra(intent, EXTRA_OUTSIDE_LINK, false);
    }
}
