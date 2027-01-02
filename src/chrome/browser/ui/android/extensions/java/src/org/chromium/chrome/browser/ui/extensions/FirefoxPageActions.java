// Copyright 2027 The tennessine Authors
// SPDX-License-Identifier: GPL-3.0-only

package org.chromium.chrome.browser.ui.extensions;

import android.graphics.Bitmap;
import android.view.View;
import android.view.ViewGroup;
import android.widget.HorizontalScrollView;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;

import org.jni_zero.CalledByNative;
import org.jni_zero.JNINamespace;
import org.jni_zero.JniPtr;
import org.jni_zero.JniType;
import org.jni_zero.JniTypeToken;
import org.jni_zero.JniUniquePtr;
import org.jni_zero.NativeMethods;

import org.chromium.base.Callback;
import org.chromium.base.supplier.NullableObservableSupplier;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.tab.Tab;
import org.chromium.chrome.browser.ui.browser_window.ChromeAndroidTask;
import org.chromium.chrome.browser.ui.browser_window.ChromeAndroidTask.NativeBrowserWindowInterface;
import org.chromium.content_public.browser.WebContents;

import java.util.function.BiConsumer;

/** The address bar buttons for Firefox add-ons, independent of toolbar pinning. */
@NullMarked
@JNINamespace("extensions")
public class FirefoxPageActions implements ExtensionsToolbarBridge.Observer {
    @JniType("::extensions::FirefoxPageActions")
    interface NativeFirefoxPageActions extends JniTypeToken {}

    private final JniUniquePtr<NativeFirefoxPageActions> mNative;
    private final ExtensionsToolbarBridge mToolbar;
    private final NullableObservableSupplier<Tab> mCurrentTab;
    private final Callback<@Nullable Tab> mTabObserver = tab -> update();
    private final Runnable mUpdate = this::update;
    private final HorizontalScrollView mContainer;
    private final LinearLayout mButtons;
    private final BiConsumer<String, ExtensionActionPopupContents> mShowPopup;

    public FirefoxPageActions(
            HorizontalScrollView container,
            ChromeAndroidTask task,
            Profile profile,
            ExtensionsToolbarBridge toolbar,
            NullableObservableSupplier<Tab> currentTab,
            BiConsumer<String, ExtensionActionPopupContents> showPopup) {
        mContainer = container;
        mButtons = new LinearLayout(container.getContext());
        mContainer.addView(mButtons);
        mToolbar = toolbar;
        mCurrentTab = currentTab;
        mShowPopup = showPopup;
        mNative =
                FirefoxPageActionsJni.get()
                        .init(this, task.getOrCreateNativeBrowserWindow(profile));
        mToolbar.addObserver(this);
        mCurrentTab.addSyncObserver(mTabObserver);
        onActionsInitialized();
    }

    public void destroy() {
        mCurrentTab.removeObserver(mTabObserver);
        mToolbar.removeObserver(this);
        mContainer.removeCallbacks(mUpdate);
        mContainer.removeView(mButtons);
        mNative.destroy();
    }

    @Override
    public void onActionsInitialized() {
        FirefoxPageActionsJni.get().rebuild(mNative);
        update();
    }

    @Override
    public void onActionAdded(String id) {
        onActionsInitialized();
    }

    @Override
    public void onActionRemoved(String id) {
        if (FirefoxPageActionsJni.get().hasAction(mNative, id)) onActionsInitialized();
    }

    @Override
    public void onActiveWebContentsChanged(@Nullable WebContents contents) {
        scheduleUpdate();
    }

    @Override
    public void onActionUpdated(String id) {
        if (FirefoxPageActionsJni.get().hasAction(mNative, id)) scheduleUpdate();
    }

    @CalledByNative
    private void scheduleUpdate() {
        // Navigation clears a second action just after notifying about the first.
        mContainer.removeCallbacks(mUpdate);
        mContainer.post(mUpdate);
    }

    @CalledByNative
    private @JniType("content::WebContents*") @Nullable WebContents currentContents() {
        Tab tab = mCurrentTab.get();
        return tab == null ? null : tab.getWebContents();
    }

    private void update() {
        float density = mContainer.getResources().getDisplayMetrics().density;
        int count = FirefoxPageActionsJni.get().update(mNative, density);
        if (mButtons.getChildCount() > count) {
            mButtons.removeViews(count, mButtons.getChildCount() - count);
        }
        // Keep room for the URL even if several add-ons match the same tab.
        ViewGroup.LayoutParams params = mContainer.getLayoutParams();
        int width =
                count == 0
                        ? ViewGroup.LayoutParams.WRAP_CONTENT
                        : Math.min(count, 2) * buttonWidth();
        if (params.width != width) {
            params.width = width;
            mContainer.setLayoutParams(params);
        }
    }

    private int buttonWidth() {
        return Math.round(40 * mContainer.getResources().getDisplayMetrics().density);
    }

    @CalledByNative
    private void setButton(
            int index,
            @JniType("std::string") String id,
            @JniType("std::string") String title,
            @JniType("SkBitmap") Bitmap icon) {
        ImageButton button = (ImageButton) mButtons.getChildAt(index);
        if (button == null) {
            button =
                    new ImageButton(
                            mContainer.getContext(), null, android.R.attr.borderlessButtonStyle);
            button.setScaleType(ImageView.ScaleType.FIT_CENTER);
            int pad = buttonWidth() / 5;
            button.setPadding(pad, pad, pad, pad);
            mButtons.addView(button, buttonWidth(), ViewGroup.LayoutParams.MATCH_PARENT);
        }
        button.setContentDescription(title);
        button.setTooltipText(title);
        button.setImageBitmap(icon);
        button.setTag(id);
        button.setOnClickListener(v -> FirefoxPageActionsJni.get().click(mNative, id));
    }

    public @Nullable View buttonFor(String id) {
        return mButtons.findViewWithTag(id);
    }

    @CalledByNative
    private void showPopup(@JniType("std::string") String id, ExtensionActionPopupContents contents) {
        mShowPopup.accept(id, contents);
    }

    @NativeMethods
    interface Natives {
        JniUniquePtr<NativeFirefoxPageActions> init(
                FirefoxPageActions view, JniPtr<NativeBrowserWindowInterface> browser);
        void rebuild(JniPtr<NativeFirefoxPageActions> self);
        boolean hasAction(JniPtr<NativeFirefoxPageActions> self, @JniType("std::string") String id);
        int update(JniPtr<NativeFirefoxPageActions> self, float scale);
        void click(JniPtr<NativeFirefoxPageActions> self, @JniType("std::string") String id);
    }
}
