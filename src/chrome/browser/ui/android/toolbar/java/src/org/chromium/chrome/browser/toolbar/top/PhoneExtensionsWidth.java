// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.toolbar.top;

import android.view.View;
import android.view.View.MeasureSpec;

import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.browser.layouts.toolbar.ToolbarWidthConsumer;
import org.chromium.chrome.browser.toolbar.R;
import org.chromium.chrome.browser.toolbar.extensions.ExtensionsToolbarCoordinator;

/**
 * Fits the extensions' buttons into a phone's toolbar, as ToolbarTablet's width consumers do on a
 * tablet. The location bar keeps at least 120dp, or a quarter of the toolbar where that is wider,
 * as in landscape. Pinned extensions that don't fit in what the other buttons leave are in the
 * extensions menu, as on desktop. The extensions menu's button shows even without room: it is the
 * toolbar's way to them.
 */
@NullMarked
final class PhoneExtensionsWidth {
    // About 15 characters of a URL.
    private static final int MIN_LOCATION_BAR_WIDTH_DP = 120;

    private PhoneExtensionsWidth() {}

    /** Call it from the toolbar's onMeasure(), with the toolbar's width, before it measures. */
    static void fit(View toolbar, ExtensionsToolbarCoordinator extensions, int toolbarWidth) {
        View container = toolbar.findViewById(R.id.extensions_toolbar_container);
        if (container == null || !(container.getParent() instanceof View parent)) return;
        // Hidden in Settings > Toolbar layout.
        if (parent.getVisibility() == View.GONE) return;

        // The start side as ToolbarPhone lays it out: its buttons there overlap.
        int start =
                Math.max(
                        width(toolbar, toolbar.findViewById(R.id.toolbar_start_buttons)),
                        Math.max(
                                width(toolbar, toolbar.findViewById(R.id.home_button)),
                                width(toolbar, toolbar.findViewById(R.id.back_button))));
        int end = width(toolbar, toolbar.findViewById(R.id.toolbar_buttons));
        // Measured with its container above.
        int otherButtons = start + end - container.getMeasuredWidth();

        float density = toolbar.getResources().getDisplayMetrics().density;
        int locationBar = Math.max((int) (MIN_LOCATION_BAR_WIDTH_DP * density), toolbarWidth / 4);
        // A visible page action takes space inside the location bar. Reserve its width
        // before fitting pinned actions, so the URL still has room.
        View actions = toolbar.findViewById(R.id.firefox_page_actions);
        if (actions != null && actions.getVisibility() == View.VISIBLE) {
            locationBar += Math.max(0, actions.getLayoutParams().width);
        }
        int available = toolbarWidth - locationBar - otherButtons;
        ToolbarWidthConsumer menuButton = extensions.getMenuButtonWidthConsumer();
        // In ToolbarUtils.RANKED_TOOLBAR_COMPONENTS' order.
        ToolbarWidthConsumer[] consumers = {
            extensions.getPoppedOutActionWidthConsumer(),
            menuButton,
            extensions.getRequestAccessButtonWidthConsumer(),
            extensions.getActionListWidthConsumer()
        };
        for (ToolbarWidthConsumer consumer : consumers) {
            int width = consumer == menuButton ? Integer.MAX_VALUE : Math.max(0, available);
            available -= consumer.updateVisibility(width);
        }
    }

    /** The width VIEW wants, if it shows and is the toolbar's own child. */
    private static int width(View toolbar, @Nullable View view) {
        if (view == null || view.getVisibility() == View.GONE || view.getParent() != toolbar) {
            return 0;
        }
        int unspecified = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED);
        view.measure(unspecified, unspecified);
        return view.getMeasuredWidth();
    }
}
