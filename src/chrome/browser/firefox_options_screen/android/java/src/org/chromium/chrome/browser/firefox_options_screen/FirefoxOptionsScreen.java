// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.firefox_options_screen;

import static org.chromium.build.NullUtil.assumeNonNull;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.provider.Browser;

import androidx.browser.customtabs.CustomTabsIntent;

import org.jni_zero.CalledByNative;
import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;

import org.chromium.base.ApplicationStatus;
import org.chromium.base.ContextUtils;
import org.chromium.base.IntentUtils;
import org.chromium.base.task.PostTask;
import org.chromium.base.task.TaskTraits;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.LaunchIntentDispatcher;
import org.chromium.chrome.browser.app.ChromeActivity;
import org.chromium.chrome.browser.browserservices.intents.BrowserServicesIntentDataProvider.CustomTabsUiType;
import org.chromium.chrome.browser.customtabs.CustomTabIntentDataProvider;
import org.chromium.chrome.browser.night_mode.NightModeUtils;
import org.chromium.chrome.browser.night_mode.ThemeType;
import org.chromium.chrome.browser.tab.Tab;
import org.chromium.components.browser_ui.styles.SemanticColorUtils;
import org.chromium.components.embedder_support.util.UrlConstants;
import org.chromium.content_public.browser.WebContents;
import org.chromium.ui.base.WindowAndroid;
import org.chromium.url.GURL;
import org.chromium.url.Origin;

/**
 * The screen of a Firefox add-on's options page without open_in_tab, as Firefox for Android has it:
 * a custom tab over the user's page, with the add-on's name and a back button. Its window has the
 * type APP_POPUP, by which dubna's firefox_options_screen.h knows it.
 */
@NullMarked
@JNINamespace("extensions")
public final class FirefoxOptionsScreen {
    private static final String EXTRA_ADD_ON_NAME =
            "org.chromium.chrome.browser.firefox_options_screen.ADD_ON_NAME";

    /** How long Android may take from a screen's intent to its activity. */
    private static final int OPENING_MS = 500;

    private static @Nullable String sOpeningUrl;

    private FirefoxOptionsScreen() {}

    /** Opens `url` in the screen, over the activity of `window`. False if that has gone. */
    @CalledByNative
    private static boolean show(
            WindowAndroid window,
            @JniType("std::string") String addOnName,
            @JniType("std::string") String url) {
        Activity activity = window.getActivity().get();
        if (activity == null) return false;
        if (url.equals(sOpeningUrl) || isOpen(activity, url)) return true;

        CustomTabsIntent customTab =
                new CustomTabsIntent.Builder()
                        .setShowTitle(true)
                        .setShareState(CustomTabsIntent.SHARE_STATE_OFF)
                        .setColorScheme(getColorScheme())
                        .build();
        customTab.intent.setData(Uri.parse(url));
        Intent intent =
                LaunchIntentDispatcher.createCustomTabActivityIntent(activity, customTab.intent);
        intent.setPackage(activity.getPackageName());
        intent.putExtra(Browser.EXTRA_APPLICATION_ID, activity.getPackageName());
        intent.putExtra(CustomTabIntentDataProvider.EXTRA_UI_TYPE, CustomTabsUiType.POPUP);
        // Until the page paints: no white flash in the dark theme.
        intent.putExtra(
                CustomTabIntentDataProvider.EXTRA_INITIAL_BACKGROUND_COLOR,
                SemanticColorUtils.getDefaultBgColor(activity));
        intent.putExtra(EXTRA_ADD_ON_NAME, addOnName);
        IntentUtils.addTrustedIntentExtras(intent);
        activity.startActivity(intent);
        sOpeningUrl = url;
        PostTask.postDelayedTask(
                TaskTraits.UI_DEFAULT,
                () -> {
                    if (url.equals(sOpeningUrl)) sOpeningUrl = null;
                },
                OPENING_MS);
        return true;
    }

    /** Whether `intent` opens such a screen. Another app can't make one. */
    public static boolean isScreen(@Nullable Intent intent) {
        return intent != null
                && IntentUtils.safeHasExtra(intent, EXTRA_ADD_ON_NAME)
                && IntentUtils.isTrustedIntentFromSelf(intent);
    }

    /** Whether the activity of `context` is such a screen. */
    public static boolean isShownIn(Context context) {
        return isScreen(getIntent(context));
    }

    /**
     * Whether `tab`, in the screen of `context`, has a page of the screen's add-on. Only then does
     * the toolbar hide the address: a website or another extension can get into the screen too.
     */
    public static boolean isAddOnPage(Context context, @Nullable Tab tab) {
        // The screen before its first tab.
        if (tab == null) return true;

        Intent intent = getIntent(context);
        Uri options = intent == null ? null : intent.getData();
        if (options == null) return false;

        GURL url = getLoadedUrl(tab);
        // Before its first page, a tab may wait for the options only: another extension can open
        // a tab in the screen, and Android can restore one with a website. A tab that a page opened
        // has a parent, and its empty document can have that page's content.
        if (url.isEmpty()) {
            return tab.getParentId() == Tab.INVALID_TAB_ID
                    && tab.getUrl().getSpec().equals(options.toString());
        }
        // A page that is missing or blocked has its address too, but an opaque origin.
        Origin origin = assumeNonNull(tab.getWebContents()).getMainFrame().getLastCommittedOrigin();
        return UrlConstants.CHROME_EXTENSION_SCHEME.equals(url.getScheme())
                && url.getHost().equals(options.getHost())
                && origin != null
                && !origin.isOpaque();
    }

    /**
     * The toolbar's title in the screen: the add-on's name for its own pages, and none for an empty
     * document, which has no address to show beside a title of its choice. Null for other pages,
     * which show their own title and address, and outside the screen.
     */
    public static @Nullable String getTitle(Context context, @Nullable Tab tab) {
        Intent intent = getIntent(context);
        if (intent == null || !isScreen(intent)) return null;
        if (isAddOnPage(context, tab)) {
            return IntentUtils.safeGetStringExtra(intent, EXTRA_ADD_ON_NAME);
        }
        return getLoadedUrl(tab).isEmpty() ? "" : null;
    }

    private static @Nullable Intent getIntent(Context context) {
        Activity activity = ContextUtils.activityFromContext(context);
        return activity == null ? null : activity.getIntent();
    }

    /** The address of the page that `tab` shows, not of one that it still waits for. */
    private static GURL getLoadedUrl(@Nullable Tab tab) {
        WebContents webContents = tab == null ? null : tab.getWebContents();
        return webContents == null ? GURL.emptyGURL() : webContents.getLastCommittedUrl();
    }

    /**
     * Whether the screen with the options page `url` is open over `activity`. One where the user
     * followed a link to another page closes, so that the options open again.
     */
    private static boolean isOpen(Activity activity, String url) {
        GURL options = new GURL(url);
        for (Activity screen : ApplicationStatus.getRunningActivities()) {
            if (screen.isFinishing()
                    || screen.getTaskId() != activity.getTaskId()
                    || !isShownIn(screen)
                    || !url.equals(screen.getIntent().getDataString())) {
                continue;
            }
            Tab tab = ((ChromeActivity) screen).getActivityTabProvider().get();
            if (isAddOnPage(screen, tab)) {
                GURL page = getLoadedUrl(tab);
                if (page.isEmpty() || page.getPath().equals(options.getPath())) return true;
            }
            screen.finish();
        }
        return false;
    }

    private static int getColorScheme() {
        switch (NightModeUtils.getThemeSetting()) {
            case ThemeType.LIGHT:
                return CustomTabsIntent.COLOR_SCHEME_LIGHT;
            case ThemeType.DARK:
                return CustomTabsIntent.COLOR_SCHEME_DARK;
            default:
                return CustomTabsIntent.COLOR_SCHEME_SYSTEM;
        }
    }
}
