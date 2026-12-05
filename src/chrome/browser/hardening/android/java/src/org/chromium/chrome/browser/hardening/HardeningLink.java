// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.hardening;

import android.content.Context;
import android.util.AttributeSet;

import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.components.browser_ui.settings.ChromeBasePreference;

/**
 * Settings > Privacy and security's row that opens HardeningSettings (tennessine/hardening.patch),
 * with dubna's title in the browser's language.
 */
@NullMarked
public class HardeningLink extends ChromeBasePreference {
    public HardeningLink(Context context, @Nullable AttributeSet attrs) {
        super(context, attrs);
        setTitle(HardeningBridgeJni.get().getPageTitle());
        setSummary(HardeningBridgeJni.get().getIntro());
        setFragment(HardeningSettings.class.getName());
    }
}
