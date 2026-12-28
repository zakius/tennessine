// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.webapps;

import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewStub;
import android.widget.FrameLayout;

import org.chromium.build.annotations.NullMarked;
import org.chromium.build.annotations.Nullable;
import org.chromium.chrome.R;
import org.chromium.chrome.browser.toolbar.extensions.ExtensionsToolbarCoordinator;

/** One set of actions per app window. Android moves the controls into the header in desktop mode. */
@NullMarked
public final class WebappExtensions extends FrameLayout {
    private final FrameLayout mLocationBar;
    private final View mTitle;
    private final ViewStub mStub;
    private @Nullable ExtensionsToolbarCoordinator mExtensions;

    public WebappExtensions(FrameLayout locationBar) {
        super(locationBar.getContext());
        mLocationBar = locationBar;
        mTitle = locationBar.findViewById(R.id.title_url_container);
        mStub = new ViewStub(getContext());
        mStub.setInflatedId(R.id.extensions_toolbar_container);
        addView(mStub, LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT);
        setHeader(null);
    }

    public ViewStub getStub() {
        return mStub;
    }

    public void setCoordinator(@Nullable ExtensionsToolbarCoordinator extensions) {
        mExtensions = extensions;
        if (extensions != null) extensions.pinMenuButtonForInstalledApp();
        requestLayout();
    }

    public void setHeader(@Nullable ViewStub headerSlot) {
        ViewGroup parent = headerSlot == null ? mLocationBar : (ViewGroup) headerSlot.getParent();
        if (parent == getParent()) return;
        if (getParent() instanceof ViewGroup old) old.removeView(this);
        if (headerSlot == null) {
            // FrameLayout measures in child order. Reserve our width before it measures the title.
            mLocationBar.addView(this, 0, new LayoutParams(
                    LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT,
                    Gravity.END | Gravity.CENTER_VERTICAL));
        } else {
            reserveTitleMargin(0);
            parent.addView(this, parent.indexOfChild(headerSlot), headerSlot.getLayoutParams());
        }
    }

    @Override
    protected void onMeasure(int widthSpec, int heightSpec) {
        boolean phone = getParent() == mLocationBar;
        if (mExtensions != null) {
            int room = MeasureSpec.getSize(widthSpec);
            if (phone) {
                // Leave room for the origin, as the regular phone toolbar does.
                room -= Math.max((int) (120 * getResources().getDisplayMetrics().density), room / 4);
            }
            room -= mExtensions.getMenuButtonWidthConsumer().updateVisibility(Math.max(0, room));
            room -= mExtensions.getPoppedOutActionWidthConsumer().updateVisibility(Math.max(0, room));
            room -= mExtensions.getRequestAccessButtonWidthConsumer().updateVisibility(Math.max(0, room));
            mExtensions.getActionListWidthConsumer().updateVisibility(Math.max(0, room));
        }
        super.onMeasure(widthSpec, heightSpec);
        if (phone) reserveTitleMargin(getMeasuredWidth());
    }

    private void reserveTitleMargin(int width) {
        LayoutParams params = (LayoutParams) mTitle.getLayoutParams();
        if (params.getMarginEnd() == width) return;
        params.setMarginEnd(width);
        params.resolveLayoutDirection(mTitle.getLayoutDirection());
        mTitle.requestLayout();
    }
}
