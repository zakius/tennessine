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
import org.chromium.chrome.browser.hardening.HardeningBridgeJni;
import org.chromium.chrome.browser.hardening.HardeningSettings;
import org.chromium.chrome.browser.settings.ChromeBaseSettingsFragment;
import org.chromium.chrome.browser.settings.SettingsNavigationFactory;
import org.chromium.components.browser_ui.settings.ChromeBaseListPreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreferenceCategory;
import org.chromium.components.browser_ui.settings.TextMessagePreference;

/**
 * Setup, as oganesson's chrome://settings/setup: what the browser does by itself, chosen before it
 * does any of it, and the privacy and hardening opt-ins. Until setup is finished (dubna's browser_traffic::SetupFinished), every browser
 * traffic row is held, so the browser contacts only the pages the user opens. Startup opens it
 * over the first tab until then; Settings > About runs it again. Each page shows the settings as
 * they are, so a profile from before setup sees its own choices. It finishes in one of three
 * ways: Use defaults or Paranoid mode on the first page, or Keep these choices and finish on every
 * later one. One fragment shows one page at a time.
 */
@NullMarked
public class SetupSettings extends ChromeBaseSettingsFragment {
    // The pages, in order.
    private static final int WELCOME = 0;
    private static final int TRAFFIC = 1;
    private static final int PRIVACY = 2;
    private static final int HARDENING = 3;
    private static final int LAST = HARDENING;

    private static final String PAGE_KEY = "setup_page";
    private static final String ANSWERED_SERVER_KEY = "setup_answered_server";

    // Startup opens setup once per run of the browser: closing it leaves the browser, held.
    private static boolean sShown;

    private final SettableMonotonicObservableSupplier<String> mPageTitle =
            ObservableSuppliers.createMonotonic();
    private int mPage = WELCOME;
    // The saved server that last answered Test: while a row goes through the server, the traffic
    // page goes on only with one, as oganesson's setup does.
    private String mAnsweredServer = "";
    // Whether the user left the page since it was built.
    private boolean mLeft;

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
        // A recreated activity (font size, display size, language, or the process ended in the
        // background) recreates the fragment: the page, and the server that answered Test, stay.
        if (savedInstanceState != null) {
            mPage = savedInstanceState.getInt(PAGE_KEY, WELCOME);
            mAnsweredServer = savedInstanceState.getString(ANSWERED_SERVER_KEY, "");
        }
        showPage();
    }

    @Override
    public void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putInt(PAGE_KEY, mPage);
        outState.putString(ANSWERED_SERVER_KEY, mAnsweredServer);
    }

    @Override
    public void onPause() {
        super.onPause();
        mLeft = true;
    }

    @Override
    public void onResume() {
        super.onResume();
        // Back from Browser traffic's rows, or from Extensions, where uBlock Origin may have been
        // turned on or off.
        if (mLeft && mPage == TRAFFIC) showPage();
        mLeft = false;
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
            } else if (mPage == PRIVACY) {
                addPrivacy(screen);
            } else {
                addHardening(screen);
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
                        + " Privacy and hardening options as they come.",
                () -> {
                    useDefaults();
                    finish();
                });
        addButton(
                screen,
                "Paranoid mode",
                "Browser traffic Shut in: nothing downloads unless you ask. Every privacy and"
                        + " hardening option on.",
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
        rows.getExtras().putBoolean(BrowserTrafficSettings.FROM_SETUP, true);
        screen.addPreference(rows);

        // Through my server, or rows of Custom through it.
        if (needsServer()) {
            EditTextPreference server =
                    BrowserTrafficSettings.createServerPreference(context, this::showPage);
            ChromeBasePreference test =
                    BrowserTrafficSettings.createTestPreference(
                            context,
                            answeredServer -> {
                                mAnsweredServer = answeredServer;
                                if (serverAnswered() && isAdded()) showPage();
                            });
            BrowserTrafficSettings.refreshServer(server, test);
            if (serverAnswered()) test.setSummary("Server answered.");
            screen.addPreference(server);
            screen.addPreference(test);
        }
        if (BrowserTrafficBridgeJni.get().getPreset() == BrowserTrafficBridge.PRESET_SHUT_IN) {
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

    private void addHardening(PreferenceScreen screen) {
        addText(
                screen,
                HardeningBridgeJni.get().getPageTitle(),
                HardeningBridgeJni.get().getIntro());
        HardeningSettings.addItems(screen, getProfile());
    }

    private void addFooter(PreferenceScreen screen) {
        ChromeBasePreferenceCategory footer =
                new ChromeBasePreferenceCategory(screen.getContext(), null);
        screen.addPreference(footer);
        boolean blocked = mPage == TRAFFIC && needsServer() && !serverAnswered();
        if (mPage < LAST) {
            String note = blocked ? "Test the server to continue." : null;
            addButton(footer, "Next", note, () -> go(mPage + 1)).setEnabled(!blocked);
        }
        addButton(footer, "Keep these choices and finish", null, this::finish)
                .setEnabled(!blocked);
        addButton(footer, "Back", null, () -> go(mPage - 1));
    }

    private static boolean needsServer() {
        for (int row : BrowserTrafficBridgeJni.get().getShownRows()) {
            if (BrowserTrafficBridgeJni.get().isProxied(row)) return true;
        }
        return false;
    }

    private boolean serverAnswered() {
        String server = BrowserTrafficBridgeJni.get().getServer();
        return !server.isEmpty() && server.equals(mAnsweredServer);
    }

    private void useDefaults() {
        BrowserTrafficBridgeJni.get().applyPreset(BrowserTrafficBridge.PRESET_DIRECT);
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            PrivacyOptIns.reset(getProfile(), optIn);
        }
        HardeningBridgeJni.get().setAll(false, getProfile());
    }

    private void paranoid() {
        BrowserTrafficBridgeJni.get().applyPreset(BrowserTrafficBridge.PRESET_SHUT_IN);
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            PrivacyOptIns.set(getProfile(), optIn, true);
        }
        HardeningBridgeJni.get().setAll(true, getProfile());
    }

    private void finish() {
        BrowserTrafficBridgeJni.get().finishSetup();
        // Settings > Privacy and security > Hardening has Restart now.
        String restart =
                HardeningBridgeJni.get().anyNeedsRestart()
                        ? " " + HardeningBridgeJni.get().getRestartPending()
                        : "";
        Toast.makeText(
                        requireContext(),
                        "Setup finished. Settings keeps each choice." + restart,
                        Toast.LENGTH_LONG)
                .show();
        requireActivity().finish();
    }

    private static void addText(PreferenceScreen screen, String title, String text) {
        TextMessagePreference message = new TextMessagePreference(screen.getContext(), null);
        message.setTitle(title);
        message.setSummary(text);
        screen.addPreference(message);
    }

    private static ChromeBasePreference addButton(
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
        return button;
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
