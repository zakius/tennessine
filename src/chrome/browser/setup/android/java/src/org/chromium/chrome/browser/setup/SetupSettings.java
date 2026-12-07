// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.setup;

import android.app.role.RoleManager;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.provider.Settings;
import android.widget.Toast;

import androidx.fragment.app.Fragment;
import androidx.preference.EditTextPreference;
import androidx.preference.Preference;
import androidx.preference.PreferenceGroup;
import androidx.preference.PreferenceScreen;

import org.json.JSONObject;

import org.chromium.base.CommandLine;
import org.chromium.base.ContextUtils;
import org.chromium.base.DeviceInfo;
import org.chromium.base.supplier.MonotonicObservableSupplier;
import org.chromium.base.supplier.ObservableSuppliers;
import org.chromium.base.supplier.SettableMonotonicObservableSupplier;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.R;
import org.chromium.chrome.browser.app_icon.AppIconSettings;
import org.chromium.chrome.browser.appearance.settings.AppearanceSettingsFragment;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficBridge;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficBridgeJni;
import org.chromium.chrome.browser.browser_traffic.BrowserTrafficSettings;
import org.chromium.chrome.browser.browser_traffic.UpdateListsPreference;
import org.chromium.chrome.browser.clear_on_exit.ClearOnExit;
import org.chromium.chrome.browser.firefox_sync.FirefoxSyncBridge;
import org.chromium.chrome.browser.firefox_sync.FirefoxSyncSettings;
import org.chromium.chrome.browser.flags.ChromeSwitches;
import org.chromium.chrome.browser.hardening.HardeningBridgeJni;
import org.chromium.chrome.browser.hardening.HardeningSettings;
import org.chromium.chrome.browser.history_saving.HistorySavingSwitches;
import org.chromium.chrome.browser.night_mode.NightModeUtils;
import org.chromium.chrome.browser.night_mode.settings.ThemeSettingsFragment;
import org.chromium.chrome.browser.preferences.Pref;
import org.chromium.chrome.browser.search_engines.TemplateUrlServiceFactory;
import org.chromium.chrome.browser.search_engines.settings.SearchEngineSettings;
import org.chromium.chrome.browser.settings.ChromeBaseSettingsFragment;
import org.chromium.chrome.browser.settings.SettingsNavigationFactory;
import org.chromium.chrome.browser.toolbar.settings.AddressBarPreference;
import org.chromium.chrome.browser.toolbar.settings.AddressBarSettingsFragment;
import org.chromium.chrome.browser.ui.bottombar.BottomBarConfigUtils;
import org.chromium.components.browser_ui.settings.ChromeBaseListPreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreferenceCategory;
import org.chromium.components.browser_ui.settings.ChromeSwitchPreference;
import org.chromium.components.browser_ui.settings.TextMessagePreference;
import org.chromium.components.prefs.PrefService;
import org.chromium.components.search_engines.TemplateUrl;
import org.chromium.components.search_engines.TemplateUrlService;
import org.chromium.components.user_prefs.UserPrefs;
import org.chromium.ui.base.DeviceFormFactor;

/**
 * Setup, as oganesson's chrome://settings/setup, in its order: Firefox Sync, what the browser does
 * by itself (chosen before it does any of it), the search engine, the look, passwords, the privacy
 * and hardening opt-ins, and the default browser. Until setup is finished (dubna's
 * browser_traffic::SetupFinished), every browser traffic row is held, so the browser contacts only
 * the pages the user opens. Startup opens it over the first tab until then; Settings > About runs
 * it again. Each page shows the settings as they are, so a profile from before setup sees its own
 * choices. A choice that has its own settings screen opens it, and the page shows it again on the
 * way back. It finishes in one of three ways: Use defaults or Paranoid mode on the first page, or
 * Keep these choices and finish on every later one. One fragment shows one page at a time.
 */
@NullMarked
public class SetupSettings extends ChromeBaseSettingsFragment {
    // The pages, in order.
    private static final int WELCOME = 0;
    private static final int SYNC = 1;
    private static final int TRAFFIC = 2;
    private static final int SEARCH = 3;
    private static final int LOOK = 4;
    private static final int PASSWORDS = 5;
    private static final int PRIVACY = 6;
    private static final int HARDENING = 7;
    private static final int DEFAULT_BROWSER = 8;
    private static final int LAST = DEFAULT_BROWSER;

    private static final String PAGE_KEY = "setup_page";
    private static final String ANSWERED_SERVER_KEY = "setup_answered_server";
    // In the app's shared preferences: the page an unfinished setup is on, so that after Restart
    // now on the hardening page, startup opens setup there again.
    private static final String SAVED_PAGE_KEY = "tennessine.setup_page";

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
    // The Firefox Sync page's, while the fragment lives: a server change shows the page again.
    private @Nullable FirefoxSyncBridge mSyncBridge;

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
        mPageTitle.set(BrowserTrafficBridge.string("IDS_SETUP_TITLE"));
        // A recreated activity (font size, display size, language, or the process ended in the
        // background) recreates the fragment: the page, and the server that answered Test, stay.
        if (savedInstanceState != null) {
            mPage = savedInstanceState.getInt(PAGE_KEY, WELCOME);
            mAnsweredServer = savedInstanceState.getString(ANSWERED_SERVER_KEY, "");
        } else if (!BrowserTrafficBridgeJni.get().isSetupFinished()) {
            mPage = ContextUtils.getAppSharedPreferences().getInt(SAVED_PAGE_KEY, WELCOME);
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
        // Back from a choice's own screen (Browser traffic's rows, the search engines, Firefox
        // Sync...), from Extensions, where uBlock Origin may have been turned on or off, or from
        // Android's default browser prompt.
        if (mLeft && mPage != WELCOME) showPage();
        mLeft = false;
    }

    private void go(int page) {
        mPage = page;
        ContextUtils.getAppSharedPreferences().edit().putInt(SAVED_PAGE_KEY, page).apply();
        showPage();
    }

    private void showPage() {
        Context context = getPreferenceManager().getContext();
        PreferenceScreen screen = getPreferenceManager().createPreferenceScreen(context);
        if (mPage == WELCOME) {
            addWelcome(screen);
        } else {
            if (mPage == SYNC) {
                addSync(screen);
            } else if (mPage == TRAFFIC) {
                addTraffic(screen);
            } else if (mPage == SEARCH) {
                addSearch(screen);
            } else if (mPage == LOOK) {
                addLook(screen);
            } else if (mPage == PASSWORDS) {
                addPasswords(screen);
            } else if (mPage == PRIVACY) {
                addPrivacy(screen);
            } else if (mPage == HARDENING) {
                addHardening(screen);
            } else {
                addDefaultBrowser(screen);
            }
            addFooter(screen);
        }
        setPreferenceScreen(screen);
        // Settings styles each row by its place on the screen it last saw: a new page needs new
        // styles, or its rows get the previous page's backgrounds.
        notifyPreferencesUpdated();
    }

    private void addWelcome(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_WELCOME_TITLE"), string("IDS_SETUP_WELCOME_LEAD"));
        addButton(
                screen,
                string("IDS_SETUP_USE_DEFAULTS"),
                string("IDS_SETUP_USE_DEFAULTS_DESCRIPTION"),
                () -> {
                    useDefaults();
                    finish();
                });
        addButton(
                screen,
                string("IDS_SETUP_PARANOID"),
                string("IDS_SETUP_PARANOID_DESCRIPTION"),
                () -> {
                    paranoid();
                    finish();
                });
        addButton(screen, string("IDS_SETUP_NEXT"), null, () -> go(SYNC));
    }

    private void addSync(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_SYNC_TITLE"), string("IDS_SETUP_SYNC_LEAD", "Helium"));
        if (mSyncBridge == null) {
            mSyncBridge =
                    new FirefoxSyncBridge(
                            getProfile(),
                            () -> {
                                if (isAdded() && mPage == SYNC) showPage();
                            });
        }
        JSONObject status = mSyncBridge.getStatus();
        boolean signedIn = status.optBoolean("signedIn");
        // Before signing in: the servers to sign in with, as Settings > Firefox Sync has them.
        if (!signedIn) FirefoxSyncSettings.addServerRows(screen, mSyncBridge, status);
        String title = signedIn ? status.optString("email") : string("IDS_SETUP_SYNC_NOW");
        addLink(screen, title, getString(R.string.setup_sync_open), FirefoxSyncSettings.class);
    }

    @Override
    public void onDestroy() {
        if (mSyncBridge != null) {
            mSyncBridge.destroy();
            mSyncBridge = null;
        }
        super.onDestroy();
    }

    private void addTraffic(PreferenceScreen screen) {
        Context context = screen.getContext();
        addText(screen, string("IDS_SETUP_TRAFFIC_TITLE"), string("IDS_SETUP_TRAFFIC_LEAD"));
        ChromeBaseListPreference preset =
                BrowserTrafficSettings.createPresetPreference(context, this::showPage);
        BrowserTrafficSettings.refreshPreset(preset);
        screen.addPreference(preset);

        ChromeBasePreference rows = new ChromeBasePreference(context);
        rows.setTitle(string("IDS_SETUP_CHOOSE_EACH_ROW"));
        rows.setSummary(string("IDS_SETUP_CHOOSE_EACH_ROW_DESCRIPTION"));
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
            if (serverAnswered()) test.setSummary(string("IDS_BROWSER_TRAFFIC_SERVER_ANSWERED"));
            screen.addPreference(server);
            screen.addPreference(test);
        }
        if (BrowserTrafficBridgeJni.get().getPreset() == BrowserTrafficBridge.PRESET_SHUT_IN) {
            screen.addPreference(new UpdateListsPreference(context, getProfile()));
        }
    }

    private void addSearch(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_SEARCH_TITLE"), string("IDS_SETUP_SEARCH_LEAD"));
        TemplateUrlService service = TemplateUrlServiceFactory.getForProfile(getProfile());
        @Nullable String engine = null;
        if (service.isLoaded()) {
            TemplateUrl chosen = service.getDefaultSearchEngineTemplateUrl();
            if (chosen != null) engine = chosen.getShortName();
        } else {
            service.runWhenLoaded(
                    () -> {
                        if (isAdded() && mPage == SEARCH) showPage();
                    });
            service.load();
        }
        addLink(
                screen,
                getString(R.string.search_engine_settings),
                engine,
                SearchEngineSettings.class);
    }

    private void addLook(PreferenceScreen screen) {
        Context context = screen.getContext();
        addText(screen, AppearanceSettingsFragment.getTitle(context), null);
        addLink(
                screen,
                getString(R.string.theme_settings),
                NightModeUtils.getThemeSettingTitle(context, NightModeUtils.getThemeSetting()),
                ThemeSettingsFragment.class);
        if (addressBarMovable(context)) {
            addLink(
                    screen,
                    AddressBarSettingsFragment.getTitle(context),
                    getString(
                            AddressBarPreference.isToolbarConfiguredToShowOnTop()
                                    ? R.string.address_bar_settings_top
                                    : R.string.address_bar_settings_bottom),
                    AddressBarSettingsFragment.class);
        }
        addLink(screen, getString(R.string.app_icon_title), null, AppIconSettings.class);
    }

    /**
     * Whether Settings has Address bar, on its main page or under Appearance: not on a tablet, nor
     * in a car (MainSettings and AppearanceSettingsFragment).
     */
    private static boolean addressBarMovable(Context context) {
        return BottomBarConfigUtils.shouldMoveToolbarSettingsToAppearance(context)
                || (!DeviceInfo.isAutomotive()
                        && (DeviceInfo.isFoldable()
                                || !DeviceFormFactor.isNonMultiDisplayContextOnTablet(context)));
    }

    private void addPasswords(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_STEP_PASSWORDS"), string("IDS_SETUP_PASSWORDS_LEAD"));
        PrefService prefs = UserPrefs.get(getProfile());
        ChromeSwitchPreference save = new ChromeSwitchPreference(screen.getContext());
        save.setTitle(string("IDS_SETUP_PASSWORDS_SAVE"));
        save.setSummary(string("IDS_SETUP_PASSWORDS_SAVE_DESCRIPTION"));
        save.setChecked(prefs.getBoolean(Pref.CREDENTIALS_ENABLE_SERVICE));
        save.setEnabled(!prefs.isManagedPreference(Pref.CREDENTIALS_ENABLE_SERVICE));
        save.setOnPreferenceChangeListener(
                (pref, value) -> {
                    prefs.setBoolean(Pref.CREDENTIALS_ENABLE_SERVICE, (Boolean) value);
                    return true;
                });
        screen.addPreference(save);
    }

    private void addPrivacy(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_STEP_PRIVACY"), string("IDS_SETUP_PRIVACY_NOTE"));
        for (int optIn = 0; optIn < PrivacyOptIns.COUNT; optIn++) {
            screen.addPreference(new PrivacyOptInSwitch(screen.getContext(), optIn));
        }
        // As Settings > Privacy and security has them, in the order they are added here.
        ClearOnExit.addSwitchTo(screen, Preference.DEFAULT_ORDER);
        HistorySavingSwitches.addTo(
                screen, getProfile(), Preference.DEFAULT_ORDER, this::notifyPreferencesUpdated);
    }

    private void addHardening(PreferenceScreen screen) {
        addText(
                screen,
                HardeningBridgeJni.get().getPageTitle(),
                HardeningBridgeJni.get().getIntro());
        HardeningSettings.addItems(screen, getProfile(), this::notifyPreferencesUpdated);
    }

    private void addDefaultBrowser(PreferenceScreen screen) {
        addText(screen, string("IDS_SETUP_DEFAULT_TITLE"), string("IDS_SETUP_DEFAULT_LEAD"));
        boolean isDefault =
                requireContext()
                        .getSystemService(RoleManager.class)
                        .isRoleHeld(RoleManager.ROLE_BROWSER);
        String note = isDefault ? getString(R.string.setup_default_already) : null;
        addButton(screen, string("IDS_SETUP_MAKE_DEFAULT"), note, this::makeDefault)
                .setEnabled(!isDefault);
    }

    /**
     * Android's prompt for the browser role. Where Android has no such role, or no longer shows
     * the prompt (after the user dismissed it twice), its Default apps page.
     */
    private void makeDefault() {
        RoleManager roles = requireContext().getSystemService(RoleManager.class);
        if (roles.isRoleAvailable(RoleManager.ROLE_BROWSER)) {
            requireActivity()
                    .startActivityForResult(
                            roles.createRequestRoleIntent(RoleManager.ROLE_BROWSER), 0);
        } else {
            startActivity(new Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS));
        }
    }

    private void addFooter(PreferenceScreen screen) {
        ChromeBasePreferenceCategory footer =
                new ChromeBasePreferenceCategory(screen.getContext(), null);
        screen.addPreference(footer);
        boolean blocked = mPage == TRAFFIC && needsServer() && !serverAnswered();
        if (mPage < LAST) {
            String note = blocked ? string("IDS_BROWSER_TRAFFIC_TEST_TO_CONTINUE") : null;
            addButton(footer, string("IDS_SETUP_NEXT"), note, () -> go(mPage + 1))
                    .setEnabled(!blocked);
        }
        addButton(footer, string("IDS_SETUP_KEEP_AND_FINISH"), null, this::finish)
                .setEnabled(!blocked);
        addButton(footer, string("IDS_SETUP_BACK"), null, () -> go(mPage - 1));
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
        ContextUtils.getAppSharedPreferences().edit().remove(SAVED_PAGE_KEY).apply();
        // Settings > Privacy and security > Hardening has Restart now.
        String restart =
                HardeningBridgeJni.get().anyNeedsRestart()
                        ? " " + HardeningBridgeJni.get().getRestartPending()
                        : "";
        Toast.makeText(
                        requireContext(),
                        string("IDS_SETUP_FINISHED") + restart,
                        Toast.LENGTH_LONG)
                .show();
        requireActivity().finish();
    }

    private static String string(String name, String... args) {
        return BrowserTrafficBridge.string(name, args);
    }

    private static void addText(PreferenceScreen screen, String title, @Nullable String text) {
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

    /** A row that opens {@code fragment}, a choice's own settings screen. */
    private static void addLink(
            PreferenceScreen screen,
            String title,
            @Nullable String summary,
            Class<? extends Fragment> fragment) {
        ChromeBasePreference link = new ChromeBasePreference(screen.getContext());
        link.setTitle(title);
        link.setSummary(summary);
        link.setFragment(fragment.getName());
        screen.addPreference(link);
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
