// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.browser_traffic;

import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;
import org.jni_zero.NativeMethods;

import org.chromium.base.Callback;
import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.profiles.Profile;

/**
 * dubna's browser traffic (components/browser_traffic) for Settings > Browser traffic and setup:
 * the rows' settings and the server, in Local State, and whether setup is finished. The browser's
 * monitor passes a change on.
 */
@NullMarked
@JNINamespace("browser_traffic")
public final class BrowserTrafficBridge {
    // browser_traffic::Row.
    public static final int CERTIFICATES = 0;
    public static final int DRM = 1;
    public static final int EXTENSIONS = 2;
    public static final int CONTENT_BLOCKER = 3;

    // browser_traffic::Preset.
    public static final int PRESET_DIRECT = 0;
    public static final int PRESET_THROUGH_SERVER = 1;
    public static final int PRESET_SHUT_IN = 2;
    public static final int PRESET_CUSTOM = 3;

    private BrowserTrafficBridge() {}

    /**
     * The string of dubna's oganesson_strings.grd named {@code name}, as
     * "IDS_BROWSER_TRAFFIC_TITLE", with {@code args} for its $1, $2 and so on: the pages' strings
     * are dubna's, translated with desktop oganesson's.
     */
    public static String string(String name, String... args) {
        return BrowserTrafficBridgeJni.get().getString(name, args);
    }

    @NativeMethods
    public interface Natives {
        int getPreset();

        void applyPreset(int preset);

        @JniType("std::vector<int32_t>")
        int[] getShownRows();

        boolean isAutomatic(int row);

        void setAutomatic(int row, boolean automatic);

        /** Whether the row can go either way, direct or through the server. */
        boolean canProxy(int row);

        boolean isProxied(int row);

        void setProxied(int row, boolean proxied);

        /** Proxied without a valid server. */
        boolean isIdle(int row);

        /** The server, or empty while there is none. */
        @JniType("std::string")
        String getServer();

        /** Empty clears it. False, and nothing changed, for an address that can't be one. */
        boolean setServer(@JniType("std::string") String url);

        boolean isHealthCheckPeriodic();

        void setHealthCheckPeriodic(boolean periodic);

        /** Asks the server for helium-services' connectivity check; false without a server. */
        void checkServer(@JniType("base::OnceCallback<void(bool)>") Callback<Boolean> callback);

        /** Whether every certificate component's update check succeeded. */
        void updateCertificatesNow(
                @JniType("base::OnceCallback<void(bool)>") Callback<Boolean> callback);

        /**
         * uBlock Origin updates its filter lists now, the way the content-blocker row routes them,
         * whatever its Download setting: for Settings, and for onboarding to offer under Shut in.
         */
        void updateContentBlockerListsNow(@JniType("Profile*") Profile profile);

        /** Whether uBlock Origin is turned on in the profile: it can't be removed. */
        boolean isContentBlockerOn(@JniType("Profile*") Profile profile);

        /**
         * Until setup is finished, every row is held: nothing downloads by itself, whatever the
         * rows say.
         */
        boolean isSetupFinished();

        void finishSetup();

        /** Milliseconds since the epoch, 0 for never. */
        long getCertificatesUpdated();

        boolean certificatesStale();

        @JniType("std::u16string")
        String getString(
                @JniType("std::string") String name,
                @JniType("std::vector<std::u16string>") String[] args);
    }
}
