// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.setup;

import android.content.Context;
import android.os.Bundle;
import android.widget.Toast;

import androidx.preference.EditTextPreference;
import androidx.preference.PreferenceGroup;
import androidx.preference.PreferenceScreen;

import org.chromium.base.CommandLine;
import org.chromium.base.supplier.MonotonicObservableSupplier;
import org.chromium.base.supplier.ObservableSuppliers;
import org.chromium.base.supplier.SettableMonotonicObservableSupplier;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficBridge;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficBridgeJni;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficSettings;
import org.chromium.chrome.browser.browser_traffic.UpdateListsPreference;
import org.chromium.chrome.browser.flags.ChromeSwitches;
import org.chromium.chrome.browser.settings.ChromeBaseSettingsFragment;
import org.chromium.chrome.browser.settings.SettingsNavigationFactory;
import org.chromium.components.browser_ui.settings.ChromeBaseListPreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreferenceCategory;
import org.chromium.components.browser_ui.settings.TextMessagePreference;

/**
 * Setup, as oganesson's chrome://settings/setup: what the browser does by itself, chosen before it
 * does any of it. Until setup is finished (dubna's browser_traffic::SetupFinished), every browser
 * traffic row is held, so the browser contacts only the pages the user opens. Startup opens it
 * over the first tab until then; Settings > About runs it again. Each page shows the settings as
 * they are, so a profile from before setup sees its own choices. It finishes in one of three
 * ways: Use defaults or Paranoid mode on the first page, or Keep these choices and finish on every
 * later one. One fragment shows one page at a time.
 */
@NullMarked
public class SetupSettings extends ChromeBaseSettingsFragment {
    // The pages, in order. The hardening opt-ins, when they come, get a page of their own after
    // Privacy, and Paranoid mode turns them on.
    private static final int WELCOME = 0;
    private static final int TRAFFIC = 1;
    private static final int PRIVACY = 2;
    private static final int LAST = PRIVACY;

    private static final String PAGE_KEY = "setup_page";

    // Startup opens setup once per run of the browser: closing it leaves the browser, held.
    private static boolean sShown;

    private final SettableMonotonicObservableSupplier<String> mPageTitle =
            ObservableSuppliers.createMonotonic();
    private int mPage = WELCOME;

    /**
     * For the tabbed activity's startup (setup.patch). --disable-fre skips it, as --no-first-run
     * skips oganesson's: the browser stays held.
     */
    public static void showIfUnfinished(Context context) {
        if (sShown
                || BrowserTrafficBridgeJni.get().isSetupFinished()
                || CommandLine.getInstance()
                        .hasSwitch(ChromeSwitches.DISABLE_FIRST_RUN_EXPERIENCE)) {
            return;
        }
        sShown = true;
        SettingsNavigationFactory.createSettingsNavigation()
                .startSettings(context, SetupSettings.class);
    }

    @Override
    public void onCreatePreferences(@Nullable Bundle savedInstanceState, @Nullable String rootKey) {
        mPageTitle.set("Setup");
        if (savedInstanceState != null) mPage = savedInstanceState.getInt(PAGE_KEY, WELCOME);
        showPage();
    }

    @Override
    public void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putInt(PAGE_KEY, mPage);
    }

    @Override
    public void onResume() {
        super.onResume();
        // Back from Browser traffic's rows, or from Extensions, where uBlock Origin may have been
        // turned on or off.
        if (mPage == TRAFFIC) showPage();
    }

    private void go(int page) {
        mPage = page;
        showPage();
    }

    private void showPage() {
        Context context = getPreferenceManager().getContext();
        PreferenceScreen screen = getPreferenceManager().createPreferenceScreen(context);
        if (mPage == WELCOME) {
            addWelcome(screen);
        } else {
            if (mPage == TRAFFIC) {
                addTraffic(screen);
            } else {
                addPrivacy(screen);
            }
            addFooter(screen);
        }
        setPreferenceScreen(screen);
    }

    private void addWelcome(PreferenceScreen screen) {
        addText(
                screen,
                "Choose what the browser does by itself",
                "Until you finish, it contacts only the sites you open: no updates, no filter"
                        + " lists, no certificate data. Settings keeps each choice, to change"
                        + " later.");
        addButton(
                screen,
                "Use defaults",
                "Browser traffic Direct: everything stays current, straight from each source."
                        + " Privacy options as they come.",
                () -> {
                    useDefaults();
                    finish();
                });
        addButton(
                screen,
                "Paranoid mode",
                "Browser traffic Shut in: nothing downloads unless you ask. Every privacy option"
                        + " on.",
                () -> {
                    paranoid();
                    finish();
                });
        addButton(screen, "Next", "Choose each one.", () -> go(TRAFFIC));
    }

    private void addTraffic(PreferenceScreen screen) {
        Context context = screen.getContext();
        addText(
                screen,
                "Browser traffic",
                "What the browser downloads by itself (certificate data, DRM, extensions, filter"
                        + " lists), and which way it goes. Websites and your downloads are not"
                        + " affected.");
        ChromeBaseListPreference preset =
                BrowserTrafficSettings.createPresetPreference(context, this::showPage);
        BrowserTrafficSettings.refreshPreset(preset);
        screen.addPreference(preset);

        ChromeBasePreference rows = new ChromeBasePreference(context);
        rows.setTitle("Choose each row");
        rows.setSummary("Custom: what each kind of download does, and which way it goes.");
        rows.setFragment(BrowserTrafficSettings.class.getName());
        screen.addPreference(rows);

        int current = BrowserTrafficBridgeJni.get().getPreset();
        if (current == BrowserTrafficBridge.PRESET_THROUGH_SERVER) {
            EditTextPreference server =
                    BrowserTrafficSettings.createServerPreference(context, this::showPage);
            ChromeBasePreference test = BrowserTrafficSettings.createTestPreference(context);
            BrowserTrafficSettings.refreshServer(server, test);
            screen.addPreference(server);
            screen.addPreference(test);
        }
        if (current == BrowserTrafficBridge.PRESET_SHUT_IN) {
            screen.addPreference(
                    new UpdateListsPreference(
                            context, getProfile(), "Update uBlock Origin's filter lists"));
        }
    }

    private void addPrivacy(PreferenceScreen screen) {
        addText(screen, "Privacy", "Settings > Privacy and security has each of these too.");
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            screen.addPreference(new PrivacyOptInSwitch(screen.getContext(), optIn));
        }
    }

    private void addFooter(PreferenceScreen screen) {
        ChromeBasePreferenceCategory footer =
                new ChromeBasePreferenceCategory(screen.getContext(), null);
        screen.addPreference(footer);
        if (mPage < LAST) addButton(footer, "Next", null, () -> go(mPage + 1));
        addButton(footer, "Keep these choices and finish", null, this::finish);
        addButton(footer, "Back", null, () -> go(mPage - 1));
    }

    private void useDefaults() {
        BrowserTrafficBridgeJni.get().applyPreset(BrowserTrafficBridge.PRESET_DIRECT);
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            PrivacyOptIns.reset(getProfile(), optIn);
        }
    }

    private void paranoid() {
        BrowserTrafficBridgeJni.get().applyPreset(BrowserTrafficBridge.PRESET_SHUT_IN);
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            PrivacyOptIns.set(getProfile(), optIn, true);
        }
    }

    private void finish() {
        BrowserTrafficBridgeJni.get().finishSetup();
        Toast.makeText(
                        requireContext(),
                        "Setup finished. Settings keeps each choice.",
                        Toast.LENGTH_SHORT)
                .show();
        requireActivity().finish();
    }

    private static void addText(PreferenceScreen screen, String title, String text) {
        TextMessagePreference message = new TextMessagePreference(screen.getContext(), null);
        message.setTitle(title);
        message.setSummary(text);
        screen.addPreference(message);
    }

    private static void addButton(
            PreferenceGroup group, String title, @Nullable String summary, Runnable action) {
        ChromeBasePreference button = new ChromeBasePreference(group.getContext());
        button.setTitle(title);
        button.setSummary(summary);
        button.setOnPreferenceClickListener(
                pref -> {
                    action.run();
                    return true;
                });
        group.addPreference(button);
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
