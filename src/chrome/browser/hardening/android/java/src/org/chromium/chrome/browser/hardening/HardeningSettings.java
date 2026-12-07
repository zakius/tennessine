// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.hardening;

import android.os.Bundle;

import androidx.preference.PreferenceGroup;
import androidx.preference.PreferenceScreen;

import org.chromium.base.supplier.MonotonicObservableSupplier;
import org.chromium.base.supplier.ObservableSuppliers;
import org.chromium.base.supplier.SettableMonotonicObservableSupplier;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.profiles.Profile;
import org.chromium.chrome.browser.settings.ChromeBaseSettingsFragment;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;
import org.chromium.components.browser_ui.settings.TextMessagePreference;

/**
 * Settings > Privacy and security > Hardening: dubna's hardening opt-ins, as setup's hardening
 * page has them (addItems), with Restart now while a change waits for a restart.
 */
@NullMarked
public class HardeningSettings extends ChromeBaseSettingsFragment {
    private final SettableMonotonicObservableSupplier<String> mPageTitle =
            ObservableSuppliers.createMonotonic();

    @Override
    public void onCreatePreferences(@Nullable Bundle savedInstanceState, @Nullable String rootKey) {
        mPageTitle.set(HardeningBridgeJni.get().getPageTitle());
        PreferenceScreen screen =
                getPreferenceManager().createPreferenceScreen(getPreferenceManager().getContext());
        TextMessagePreference intro = new TextMessagePreference(screen.getContext(), null);
        intro.setSummary(HardeningBridgeJni.get().getIntro());
        screen.addPreference(intro);
        addItems(screen, getProfile(), this::notifyPreferencesUpdated);
        setPreferenceScreen(screen);
    }

    /**
     * The switches, then Restart now, shown while a change waits for a restart. {@code
     * onRowsChanged} runs when Restart now shows or hides, for the fragment to restyle its rows.
     */
    public static void addItems(PreferenceGroup group, Profile profile, Runnable onRowsChanged) {
        ChromeBasePreference restart = new ChromeBasePreference(group.getContext());
        restart.setKey("hardening_restart");
        restart.setTitle(HardeningBridgeJni.get().getRestart());
        restart.setSummary(HardeningBridgeJni.get().getRestartPending());
        restart.setOnPreferenceClickListener(
                pref -> {
                    HardeningBridgeJni.get().restart();
                    return true;
                });
        Runnable showRestart =
                () -> {
                    boolean shown = HardeningBridgeJni.get().anyNeedsRestart();
                    if (restart.isVisible() == shown) return;
                    restart.setVisible(shown);
                    onRowsChanged.run();
                };
        for (int item : HardeningBridgeJni.get().getShownItems()) {
            group.addPreference(
                    new HardeningSwitch(group.getContext(), item, profile, showRestart));
        }
        group.addPreference(restart);
        showRestart.run();
    }

    @Override
    public MonotonicObservableSupplier<String> getPageTitle() {
        return mPageTitle;
    }

    @Override
    public @AnimationType int getAnimationType() {
        return AnimationType.PROPERTY;
    }
}
