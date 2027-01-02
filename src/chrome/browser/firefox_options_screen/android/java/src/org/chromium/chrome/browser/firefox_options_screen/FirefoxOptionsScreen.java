// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.firefox_options_screen;

import static org.chromium.build.NullUtil.assumeNonNull;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.provider.Browser;

import androidx.appcompat.content.res.AppCompatResources;
import androidx.browser.customtabs.CustomTabsIntent;

import org.jni_zero.CalledByNative;
import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;

import org.chromium.base.ApplicationStatus;
import org.chromium.base.ContextUtils;
import org.chromium.base.IntentUtils;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.R;
import org.chromium.chrome.browser.LaunchIntentDispatcher;
import org.chromium.chrome.browser.browserservices.intents.BrowserServicesIntentDataProvider.CustomTabsUiType;
import org.chromium.chrome.browser.customtabs.CustomTabIntentDataProvider;
import org.chromium.chrome.browser.night_mode.NightModeUtils;
import org.chromium.chrome.browser.night_mode.ThemeType;
import org.chromium.components.browser_ui.styles.SemanticColorUtils;
import org.chromium.components.embedder_support.util.UrlConstants;
import org.chromium.ui.base.WindowAndroid;
import org.chromium.url.GURL;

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

    private FirefoxOptionsScreen() {}

    /** Opens `url` in the screen, over the activity of `window`. False if that has gone. */
    @CalledByNative
    private static boolean show(
            WindowAndroid window,
            @JniType("std::string") String addOnName,
            @JniType("std::string") String url) {
        Activity activity = window.getActivity().get();
        if (activity == null) return false;
        if (isInFront(url)) return true;

        CustomTabsIntent customTab =
                new CustomTabsIntent.Builder()
                        .setShowTitle(true)
                        .setShareState(CustomTabsIntent.SHARE_STATE_OFF)
                        .setColorScheme(getColorScheme())
                        .setCloseButtonIcon(createBackArrow(activity))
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
        return true;
    }

    /** Whether the activity of `context` is such a screen. Another app can't start one. */
    public static boolean isShownIn(Context context) {
        Activity activity = ContextUtils.activityFromContext(context);
        return activity != null
                && IntentUtils.safeHasExtra(activity.getIntent(), EXTRA_ADD_ON_NAME)
                && IntentUtils.isTrustedIntentFromSelf(activity.getIntent());
    }

    /**
     * The toolbar's title for the page at `url`: in the screen, the add-on's name while an
     * extension's page is open. Null for a website, which shows its own title and address, and
     * outside the screen.
     */
    public static @Nullable String getTitle(Context context, GURL url) {
        boolean isWebsite =
                !url.isEmpty() && !UrlConstants.CHROME_EXTENSION_SCHEME.equals(url.getScheme());
        if (isWebsite || !isShownIn(context)) return null;
        Activity activity = assumeNonNull(ContextUtils.activityFromContext(context));
        return IntentUtils.safeGetStringExtra(activity.getIntent(), EXTRA_ADD_ON_NAME);
    }

    /** A second tap on the settings button, or a second openOptionsPage(), opens nothing more. */
    private static boolean isInFront(String url) {
        Activity front = ApplicationStatus.getLastTrackedFocusedActivity();
        return front != null
                && !front.isFinishing()
                && isShownIn(front)
                && url.equals(front.getIntent().getDataString());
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

    /** A custom tab takes only a bitmap of this size, and tints it for its toolbar. */
    private static Bitmap createBackArrow(Context context) {
        int size = context.getResources().getDimensionPixelSize(R.dimen.toolbar_icon_height);
        Drawable arrow =
                assumeNonNull(
                                AppCompatResources.getDrawable(
                                        context, R.drawable.ic_arrow_back_24dp))
                        .mutate();
        arrow.setTint(Color.BLACK);
        arrow.setLayoutDirection(context.getResources().getConfiguration().getLayoutDirection());
        arrow.setBounds(0, 0, size, size);
        Bitmap bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        arrow.draw(new Canvas(bitmap));
        return bitmap;
    }
}
