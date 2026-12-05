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

    private static final String[] PRESETS = {"Direct", "Through my server", "Shut in"};
    private static final String[] PRESET_DESCRIPTIONS = {
        "Everything stays current, straight from each source.",
        "Everything stays current, all through your Helium services server but DRM, which"
                + " only Google provides.",
        "Nothing is downloaded unless you ask. Routes stay as you set them below.",
        "Your own mix. Change any row below."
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
        intro.setSummary(
                "What the browser downloads by itself, and which way it goes. Websites and your"
                        + " downloads are not affected.");
        screen.addPreference(intro);

        mHeld = new ChromeBasePreference(context);
        mHeld.setTitle("Setup isn't finished");
        mHeld.setSummary("Until it is, nothing here downloads by itself. Tap to finish it.");
        mHeld.setFragment(SetupSettings.class.getName());
        screen.addPreference(mHeld);

        mStale = new TextMessagePreference(context, null);
        mStale.setTitle("Certificate data is out of date");
        mStale.setSummary(
                "It hasn't updated for more than a day, so a revoked certificate may still be"
                        + " trusted. Update it below, or check your server.");
        screen.addPreference(mStale);

        mPreset = createPresetPreference(context, this::refresh);
        screen.addPreference(mPreset);

        ChromeBasePreferenceCategory server = addCategory(screen, "Helium services server");
        mServer = createServerPreference(context, this::refresh);
        server.addPreference(mServer);

        mHealthCheck = new ChromeSwitchPreference(context);
        mHealthCheck.setTitle("Check the server every hour");
        mHealthCheck.setSummary(
                "While a row goes through it. Off: only when something needs it, or you test it.");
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
        automatic.setTitle("Download automatically");
        automatic.setSummary(
                row == BrowserTrafficBridge.DRM
                        ? "On: once a page has asked for protected media, kept ready for the"
                                + " next. Off: only when a page plays it."
                        : "Off: only when you ask.");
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
            proxied.setTitle("Through my server");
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
            update.setTitle("Update now");
            update.setOnPreferenceClickListener(
                    pref -> {
                        mUpdateStatus = "Checking…";
                        refresh();
                        BrowserTrafficBridgeJni.get().updateCertificatesNow(
                                done -> {
                                    mUpdateStatus = done ? "Up to date." : "Couldn't update.";
                                    if (isAdded()) refresh();
                                });
                        return true;
                    });
            category.addPreference(update);
            mUpdateCertificates = update;
        }
        if (row == BrowserTrafficBridge.CONTENT_BLOCKER) {
            mUpdateLists =
                    new UpdateListsPreference(context, getProfile(), "Update filter lists now");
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
        refreshPreset(mPreset);
        refreshServer(mServer, mTest);
        mHealthCheck.setChecked(BrowserTrafficBridgeJni.get().isHealthCheckPeriodic());
        for (RowPreferences row : mRows) {
            row.mAutomatic.setChecked(BrowserTrafficBridgeJni.get().isAutomatic(row.mRow));
            if (row.mProxied != null) {
                row.mProxied.setChecked(BrowserTrafficBridgeJni.get().isProxied(row.mRow));
                row.mProxied.setSummary(
                        BrowserTrafficBridgeJni.get().isIdle(row.mRow)
                                ? "Idle until a server is set."
                                : "Off: direct " + rowSource(row.mRow) + ".");
            }
        }
        if (mUpdateLists != null) mUpdateLists.refresh();
        if (mUpdateCertificates != null) {
            long updated = BrowserTrafficBridgeJni.get().getCertificatesUpdated();
            String when =
                    updated == 0
                            ? "Not updated yet"
                            : "Updated " + DateUtils.getRelativeTimeSpanString(updated);
            mUpdateCertificates.setSummary(
                    mUpdateStatus.isEmpty() ? when : mUpdateStatus + " " + when);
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
        preset.setTitle("Preset");
        preset.setDialogTitle("Preset");
        preset.setEntries(PRESETS);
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
                (value == BrowserTrafficBridge.PRESET_CUSTOM ? "Custom" : PRESETS[value])
                        + ": "
                        + PRESET_DESCRIPTIONS[value]);
    }

    /**
     * The server's address, for this page and setup. An address that can't be a server changes
     * nothing. {@code changed} runs after an edit.
     */
    public static EditTextPreference createServerPreference(Context context, Runnable changed) {
        // A dialog's fragment finds its preference by key.
        EditTextPreference server = new EditTextPreference(context);
        server.setKey("server");
        server.setTitle("Server");
        server.setDialogTitle("Server");
        server.setDialogMessage(
                "For the rows that go through your server: any server running helium-services."
                        + " https, or http on localhost. Nothing falls back to direct: if it's"
                        + " unreachable, those downloads wait. Empty for none.");
        server.setPersistent(false);
        server.setOnPreferenceChangeListener(
                (pref, value) -> {
                    if (!BrowserTrafficBridgeJni.get().setServer(((String) value).trim())) {
                        Toast.makeText(
                                        context,
                                        "Not a server address. Use https://host, or"
                                                + " http://localhost, with no path.",
                                        Toast.LENGTH_LONG)
                                .show();
                    }
                    changed.run();
                    return false;
                });
        return server;
    }

    /**
     * "Test the server", for this page and setup. {@code onAnswer} gets the server as it was when
     * tapped if it answered, and an empty string if it didn't.
     */
    public static ChromeBasePreference createTestPreference(
            Context context, Callback<String> onAnswer) {
        ChromeBasePreference test = new ChromeBasePreference(context);
        test.setTitle("Test the server");
        test.setOnPreferenceClickListener(
                pref -> {
                    test.setSummary("Checking…");
                    String server = BrowserTrafficBridgeJni.get().getServer();
                    BrowserTrafficBridgeJni.get().checkServer(
                            answered -> {
                                test.setSummary(
                                        answered
                                                ? "Server answered."
                                                : "No answer. The address must be https, or"
                                                        + " http on localhost, and reachable.");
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
        server.setSummary(url.isEmpty() ? "Not set" : url);
        test.setEnabled(!url.isEmpty());
    }

    private static ChromeBasePreferenceCategory addCategory(PreferenceScreen screen, String title) {
        ChromeBasePreferenceCategory category =
                new ChromeBasePreferenceCategory(screen.getContext(), null);
        category.setTitle(title);
        screen.addPreference(category);
        return category;
    }

    private static String rowTitle(int row) {
        switch (row) {
            case BrowserTrafficBridge.CERTIFICATES:
                return "Certificate security";
            case BrowserTrafficBridge.DRM:
                return "DRM (Widevine)";
            case BrowserTrafficBridge.EXTENSIONS:
                return "Extensions";
            default:
                return "Content-blocker lists";
        }
    }

    private static String rowDescription(int row) {
        switch (row) {
            case BrowserTrafficBridge.CERTIFICATES:
                return "Revoked certificates (CRLSet), trusted roots, Certificate Transparency"
                        + " logs, from Google.";
            case BrowserTrafficBridge.DRM:
                return "Needed by Netflix, Spotify and similar. Android's MediaDrm gets its"
                        + " certificates from Google, only directly.";
            case BrowserTrafficBridge.EXTENSIONS:
                return "Chrome Web Store installs, item info and updates.";
            default:
                return "uBlock Origin's filter lists, from the list authors.";
        }
    }

    private static String rowSource(int row) {
        switch (row) {
            case BrowserTrafficBridge.EXTENSIONS:
                return "from the Chrome Web Store";
            case BrowserTrafficBridge.CONTENT_BLOCKER:
                return "from the list authors";
            default:
                return "from Google";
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
