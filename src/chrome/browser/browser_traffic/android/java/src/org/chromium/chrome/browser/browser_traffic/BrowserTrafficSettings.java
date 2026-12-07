// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.browser_traffic;

import android.content.Context;
import android.os.Bundle;
import android.text.format.DateUtils;
import android.widget.Toast;

import androidx.preference.EditTextPreference;
import androidx.preference.Preference;
import androidx.preference.PreferenceScreen;

import org.chromium.base.Callback;
import org.chromium.base.supplier.MonotonicObservableSupplier;
import org.chromium.base.supplier.ObservableSuppliers;
import org.chromium.base.supplier.SettableMonotonicObservableSupplier;
import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.R;
import org.chromium.chrome.browser.settings.ChromeBaseSettingsFragment;
import org.chromium.chrome.browser.setup.SetupSettings;
import org.chromium.components.browser_ui.settings.ChromeBaseListPreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;
import org.chromium.components.browser_ui.settings.ChromeBasePreferenceCategory;
import org.chromium.components.browser_ui.settings.ChromeSwitchPreference;
import org.chromium.components.browser_ui.settings.TextMessagePreference;

import java.util.ArrayList;
import java.util.List;

/**
 * Settings > Privacy and security > Browser traffic: what the browser downloads by itself, and
 * which way it goes, as on desktop oganesson's page of the same name (dubna's browser traffic).
 * A preset sets the rows; each row has its Download setting and, where its source allows both,
 * its route. Each call takes BrowserTrafficBridgeJni.get() anew: an instance a listener captured
 * would keep that class, and the release build's R8 check requires jni_zero to discard it.
 */
@NullMarked
public class BrowserTrafficSettings extends ChromeBaseSettingsFragment {
    /** An argument: opened from setup, which this page doesn't link back to. */
    public static final String FROM_SETUP = "from_setup";

    // The presets' strings, by BrowserTrafficBridge's preset numbers. Android's DRM goes only
    // direct, which Through my server's says.
    private static final String[] PRESETS = {
        "IDS_BROWSER_TRAFFIC_PRESET_DIRECT",
        "IDS_BROWSER_TRAFFIC_PRESET_SERVER",
        "IDS_BROWSER_TRAFFIC_PRESET_SHUT_IN",
        "IDS_BROWSER_TRAFFIC_PRESET_CUSTOM"
    };
    private static final String[] PRESET_DESCRIPTIONS = {
        "IDS_BROWSER_TRAFFIC_PRESET_DIRECT_DESCRIPTION",
        "IDS_BROWSER_TRAFFIC_PRESET_SERVER_DESCRIPTION_DRM_DIRECT",
        "IDS_BROWSER_TRAFFIC_PRESET_SHUT_IN_DESCRIPTION",
        "IDS_BROWSER_TRAFFIC_PRESET_CUSTOM_DESCRIPTION"
    };

    /** A shown row's switches. */
    private static class RowPreferences {
        final int mRow;
        final ChromeSwitchPreference mAutomatic;
        final @Nullable ChromeSwitchPreference mProxied;

        RowPreferences(
                int row,
                ChromeSwitchPreference automatic,
                @Nullable ChromeSwitchPreference proxied) {
            mRow = row;
            mAutomatic = automatic;
            mProxied = proxied;
        }
    }

    private final SettableMonotonicObservableSupplier<String> mPageTitle =
            ObservableSuppliers.createMonotonic();
    private final List<RowPreferences> mRows = new ArrayList<>();
    private ChromeBasePreference mHeld;
    private TextMessagePreference mStale;
    private ChromeBaseListPreference mPreset;
    private EditTextPreference mServer;
    private ChromeSwitchPreference mHealthCheck;
    private ChromeBasePreference mTest;
    private @Nullable ChromeBasePreference mUpdateCertificates;
    private @Nullable UpdateListsPreference mUpdateLists;
    private String mUpdateStatus = "";

    @Override
    public void onCreatePreferences(@Nullable Bundle savedInstanceState, @Nullable String rootKey) {
        mPageTitle.set(getString(R.string.browser_traffic_settings_title));
        Context context = getPreferenceManager().getContext();
        PreferenceScreen screen = getPreferenceManager().createPreferenceScreen(context);
        setPreferenceScreen(screen);

        TextMessagePreference intro = new TextMessagePreference(context, null);
        intro.setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_DESCRIPTION"));
        screen.addPreference(intro);

        mHeld = new ChromeBasePreference(context);
        mHeld.setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_HELD_TITLE"));
        mHeld.setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_HELD"));
        mHeld.setFragment(SetupSettings.class.getName());
        screen.addPreference(mHeld);

        mStale = new TextMessagePreference(context, null);
        mStale.setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_STALE_MENU_ITEM"));
        mStale.setSummary(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_STALE_TOOLTIP"));
        screen.addPreference(mStale);

        mPreset = createPresetPreference(context, this::refresh);
        screen.addPreference(mPreset);

        ChromeBasePreferenceCategory server = addCategory(screen, null);
        mServer = createServerPreference(context, this::refresh);
        server.addPreference(mServer);

        mHealthCheck = new ChromeSwitchPreference(context);
        mHealthCheck.setTitle(
                BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_HEALTH_CHECK_HOURLY"));
        mHealthCheck.setSummary(
                BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_HEALTH_CHECK_HOURLY_DESCRIPTION"));
        mHealthCheck.setOnPreferenceChangeListener(
                (pref, value) -> {
                    BrowserTrafficBridgeJni.get().setHealthCheckPeriodic((Boolean) value);
                    return true;
                });
        server.addPreference(mHealthCheck);

        mTest = createTestPreference(context, answeredServer -> {});
        server.addPreference(mTest);

        for (int row : BrowserTrafficBridgeJni.get().getShownRows()) addRow(screen, row);
        refresh();
    }

    private void addRow(PreferenceScreen screen, int row) {
        Context context = screen.getContext();
        ChromeBasePreferenceCategory category = addCategory(screen, rowTitle(row));
        TextMessagePreference description = new TextMessagePreference(context, null);
        description.setSummary(rowDescription(row));
        category.addPreference(description);

        ChromeSwitchPreference automatic = new ChromeSwitchPreference(context);
        automatic.setTitle(
                BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_DOWNLOAD_AUTOMATICALLY"));
        automatic.setSummary(
                BrowserTrafficBridge.string(
                        row == BrowserTrafficBridge.DRM
                                ? "IDS_BROWSER_TRAFFIC_DRM_AUTOMATICALLY_DESCRIPTION"
                                : "IDS_BROWSER_TRAFFIC_DOWNLOAD_AUTOMATICALLY_DESCRIPTION"));
        automatic.setOnPreferenceChangeListener(
                (pref, value) -> {
                    BrowserTrafficBridgeJni.get().setAutomatic(row, (Boolean) value);
                    refresh();
                    return true;
                });
        category.addPreference(automatic);

        ChromeSwitchPreference proxied = null;
        if (BrowserTrafficBridgeJni.get().canProxy(row)) {
            proxied = new ChromeSwitchPreference(context);
            proxied.setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_PRESET_SERVER"));
            proxied.setOnPreferenceChangeListener(
                    (pref, value) -> {
                        BrowserTrafficBridgeJni.get().setProxied(row, (Boolean) value);
                        refresh();
                        return true;
                    });
            category.addPreference(proxied);
        }

        if (row == BrowserTrafficBridge.CERTIFICATES) {
            ChromeBasePreference update = new ChromeBasePreference(context);
            update.setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_UPDATE_NOW"));
            update.setOnPreferenceClickListener(
                    pref -> {
                        mUpdateStatus =
                                BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_UPDATE_CHECKING");
                        refresh();
                        BrowserTrafficBridgeJni.get().updateCertificatesNow(
                                done -> {
                                    mUpdateStatus =
                                            BrowserTrafficBridge.string(
                                                    done
                                                            ? "IDS_BROWSER_TRAFFIC_UPDATE_DONE"
                                                            : "IDS_BROWSER_TRAFFIC_UPDATE_FAILED");
                                    if (isAdded()) refresh();
                                });
                        return true;
                    });
            category.addPreference(update);
            mUpdateCertificates = update;
        }
        if (row == BrowserTrafficBridge.CONTENT_BLOCKER) {
            mUpdateLists = new UpdateListsPreference(context, getProfile());
            category.addPreference(mUpdateLists);
        }
        mRows.add(new RowPreferences(row, automatic, proxied));
    }

    /** Shows the settings as they are now: a change can move the preset or other rows. */
    private void refresh() {
        // Not under setup's own "Choose each row".
        Bundle args = getArguments();
        mHeld.setVisible(
                !BrowserTrafficBridgeJni.get().isSetupFinished()
                        && (args == null || !args.getBoolean(FROM_SETUP)));
        mStale.setVisible(BrowserTrafficBridgeJni.get().certificatesStale());
        // Settings restyles the rows, at its next layout, only when told.
        notifyPreferencesUpdated();
        refreshPreset(mPreset);
        refreshServer(mServer, mTest);
        mHealthCheck.setChecked(BrowserTrafficBridgeJni.get().isHealthCheckPeriodic());
        for (RowPreferences row : mRows) {
            row.mAutomatic.setChecked(BrowserTrafficBridgeJni.get().isAutomatic(row.mRow));
            if (row.mProxied != null) {
                row.mProxied.setChecked(BrowserTrafficBridgeJni.get().isProxied(row.mRow));
                row.mProxied.setSummary(
                        BrowserTrafficBridgeJni.get().isIdle(row.mRow)
                                ? BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_IDLE")
                                : BrowserTrafficBridge.string(
                                        "IDS_BROWSER_TRAFFIC_OFF_DIRECT", rowSource(row.mRow)));
            }
        }
        if (mUpdateLists != null) mUpdateLists.refresh();
        if (mUpdateCertificates != null) {
            long updated = BrowserTrafficBridgeJni.get().getCertificatesUpdated();
            String when =
                    updated == 0
                            ? BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_NOT_UPDATED")
                            : BrowserTrafficBridge.string(
                                    "IDS_BROWSER_TRAFFIC_UPDATED",
                                    DateUtils.getRelativeTimeSpanString(updated).toString());
            mUpdateCertificates.setSummary(
                    mUpdateStatus.isEmpty() ? when : mUpdateStatus + " · " + when);
        }
    }

    @Override
    public void onResume() {
        super.onResume();
        // Back from setup, or from Extensions, where uBlock Origin may have been turned on or off.
        refresh();
    }

    /** The preset, for this page and setup. {@code changed} runs after a choice. */
    public static ChromeBaseListPreference createPresetPreference(
            Context context, Runnable changed) {
        // A dialog's fragment finds its preference by key.
        ChromeBaseListPreference preset = new ChromeBaseListPreference(context, null);
        preset.setKey("preset");
        String title = BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_PRESET");
        preset.setTitle(title);
        preset.setDialogTitle(title);
        preset.setEntries(
                new String[] {
                    BrowserTrafficBridge.string(PRESETS[0]),
                    BrowserTrafficBridge.string(PRESETS[1]),
                    BrowserTrafficBridge.string(PRESETS[2])
                });
        preset.setEntryValues(new String[] {"0", "1", "2"});
        preset.setPersistent(false);
        preset.setOnPreferenceChangeListener(
                (pref, value) -> {
                    BrowserTrafficBridgeJni.get().applyPreset(Integer.parseInt((String) value));
                    changed.run();
                    return false;
                });
        return preset;
    }

    /** Shows the preset as it is now. */
    public static void refreshPreset(ChromeBaseListPreference preset) {
        int value = BrowserTrafficBridgeJni.get().getPreset();
        preset.setValue(value == BrowserTrafficBridge.PRESET_CUSTOM ? null : "" + value);
        preset.setSummary(
                BrowserTrafficBridge.string(PRESETS[value])
                        + ": "
                        + BrowserTrafficBridge.string(PRESET_DESCRIPTIONS[value]));
    }

    /**
     * The server's address, for this page and setup. An address that can't be a server changes
     * nothing. {@code changed} runs after an edit.
     */
    public static EditTextPreference createServerPreference(Context context, Runnable changed) {
        // A dialog's fragment finds its preference by key.
        EditTextPreference server = new EditTextPreference(context);
        server.setKey("server");
        String title = BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_SERVER");
        server.setTitle(title);
        server.setDialogTitle(title);
        server.setDialogMessage(
                BrowserTrafficBridge.string(
                        "IDS_BROWSER_TRAFFIC_SERVER_DESCRIPTION", "helium-services"));
        server.setPersistent(false);
        server.setOnPreferenceChangeListener(
                (pref, value) -> {
                    if (!BrowserTrafficBridgeJni.get().setServer(((String) value).trim())) {
                        Toast.makeText(
                                        context,
                                        BrowserTrafficBridge.string(
                                                "IDS_BROWSER_TRAFFIC_SERVER_INVALID"),
                                        Toast.LENGTH_LONG)
                                .show();
                    }
                    changed.run();
                    return false;
                });
        return server;
    }

    /**
     * Test, which tests the server, for this page and setup. {@code onAnswer} gets the server as it
     * was when tapped if it answered, and an empty string if it didn't.
     */
    public static ChromeBasePreference createTestPreference(
            Context context, Callback<String> onAnswer) {
        ChromeBasePreference test = new ChromeBasePreference(context);
        test.setTitle(BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_TEST"));
        test.setOnPreferenceClickListener(
                pref -> {
                    test.setSummary(
                            BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_UPDATE_CHECKING"));
                    String server = BrowserTrafficBridgeJni.get().getServer();
                    BrowserTrafficBridgeJni.get().checkServer(
                            answered -> {
                                test.setSummary(
                                        BrowserTrafficBridge.string(
                                                answered
                                                        ? "IDS_BROWSER_TRAFFIC_SERVER_ANSWERED"
                                                        : "IDS_BROWSER_TRAFFIC_SERVER_NO_ANSWER"));
                                onAnswer.onResult(answered ? server : "");
                            });
                    return true;
                });
        return test;
    }

    /** Shows the server as it is now. */
    public static void refreshServer(EditTextPreference server, ChromeBasePreference test) {
        String url = BrowserTrafficBridgeJni.get().getServer();
        server.setText(url);
        server.setSummary(
                url.isEmpty()
                        ? BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_SERVER_NOT_SET")
                        : url);
        test.setEnabled(!url.isEmpty());
    }

    private static ChromeBasePreferenceCategory addCategory(
            PreferenceScreen screen, @Nullable String title) {
        ChromeBasePreferenceCategory category =
                new ChromeBasePreferenceCategory(screen.getContext(), null);
        category.setTitle(title);
        screen.addPreference(category);
        return category;
    }

    /** The row's string name, as desktop's: "IDS_BROWSER_TRAFFIC_DRM". */
    private static String rowString(int row) {
        switch (row) {
            case BrowserTrafficBridge.CERTIFICATES:
                return "IDS_BROWSER_TRAFFIC_CERTIFICATES";
            case BrowserTrafficBridge.DRM:
                return "IDS_BROWSER_TRAFFIC_DRM";
            case BrowserTrafficBridge.EXTENSIONS:
                return "IDS_BROWSER_TRAFFIC_EXTENSIONS";
            default:
                return "IDS_BROWSER_TRAFFIC_CONTENT_BLOCKER";
        }
    }

    private static String rowTitle(int row) {
        return BrowserTrafficBridge.string(rowString(row));
    }

    private static String rowDescription(int row) {
        return BrowserTrafficBridge.string(rowString(row) + "_DESCRIPTION");
    }

    /** Where the row comes from when it goes direct. */
    private static String rowSource(int row) {
        switch (row) {
            case BrowserTrafficBridge.EXTENSIONS:
                return BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_FROM", "Chrome Web Store");
            case BrowserTrafficBridge.CONTENT_BLOCKER:
                return BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_FROM_LIST_AUTHORS");
            default:
                return BrowserTrafficBridge.string("IDS_BROWSER_TRAFFIC_FROM", "Google");
        }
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
