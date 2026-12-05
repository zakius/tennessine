// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.hardening;

import org.jni_zero.JNINamespace;
import org.jni_zero.JniType;
import org.jni_zero.NativeMethods;

import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.profiles.Profile;

/**
 * dubna's hardening opt-ins (chrome/browser/hardening), all off by default. An item is one of
 * hardening::Item's values; the JIT one is the profile's JavaScript optimizer setting, the others
 * are the browser's and apply after a restart.
 */
@NullMarked
@JNINamespace("hardening")
public final class HardeningBridge {
    private HardeningBridge() {}

    @NativeMethods
    public interface Natives {
        /** This platform's items, in the order the pages show them. */
        @JniType("std::vector<int32_t>")
        int[] getShownItems();

        @JniType("std::u16string")
        String getTitle(int item);

        /** With when a change applies. */
        @JniType("std::u16string")
        String getDescription(int item);

        /** False for memory tagging on a CPU without MTE, where it would do nothing. */
        boolean isAvailable(int item);

        boolean isOn(int item, @JniType("Profile*") Profile profile);

        void setOn(int item, boolean on, @JniType("Profile*") Profile profile);

        /** Setup's Paranoid mode (on) and Use defaults (off). */
        void setAll(boolean on, @JniType("Profile*") Profile profile);

        /** Whether a change waits for the browser to restart. */
        boolean anyNeedsRestart();

        void restart();

        @JniType("std::u16string")
        String getPageTitle();

        @JniType("std::u16string")
        String getIntro();

        @JniType("std::u16string")
        String getRestartPending();

        @JniType("std::u16string")
        String getRestart();
    }
}
