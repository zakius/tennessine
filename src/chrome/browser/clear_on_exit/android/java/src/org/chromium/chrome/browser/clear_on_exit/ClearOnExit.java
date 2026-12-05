// Copyright 2026 The tennessine Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package org.chromium.chrome.browser.clear_on_exit;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Process;

import androidx.preference.PreferenceGroup;

import org.chromium.base.ActivityState;
import org.chromium.base.ApplicationStatus;
import org.chromium.base.ContextUtils;
import org.chromium.base.PackageUtils;
import org.chromium.build.annotations.NullMarked;
import org.chromium.chrome.browser.lifetime.ApplicationLifetime;
import org.chromium.components.browser_ui.settings.ChromeSwitchPreference;

import java.util.Set;

/**
 * Privacy → Close tabs on exit. When it is on, a window that opens after the user quit shows none
 * of the last session's tabs. Quitting is Exit in the app menu (or the keyboard's quit), swiping
 * the last window away from Recents, or a force stop. A crash, an update, or Android ending the
 * process in the background keeps the tabs.
 */
@NullMarked
public final class ClearOnExit {
    /** The switch. */
    static final String PREF_CLOSE_TABS = "tennessine.clear_on_exit.close_tabs";

    /** Set on a quit: the next window reads it. */
    static final String PREF_QUIT_REQUESTED = "tennessine.clear_on_exit.quit_requested";

    /**
     * The last process with a window, and when it opened one. Android's record of how that
     * process ended tells whether the user quit; the processes after it that had no window, for
     * a custom tab or a download, don't count.
     */
    static final String PREF_WINDOW_PID = "tennessine.clear_on_exit.window_pid";

    static final String PREF_WINDOW_TIME = "tennessine.clear_on_exit.window_time";

    private static boolean sStarted;
    private static boolean sRestarting;
    private static int sWindows;

    private ClearOnExit() {}

    private static SharedPreferences prefs() {
        return ContextUtils.getAppSharedPreferences();
    }

    private static void markQuit() {
        prefs().edit().putBoolean(PREF_QUIT_REQUESTED, true).commit();
    }

    /**
     * Called as the browser process starts: notes a quit of the last process with a window.
     * Android keeps a few dozen exit records for the app, its renderers' included, so the record
     * is read before later processes push it out, as Chromium's BrowserExitReasonTracker reads
     * its own.
     */
    public static void onBrowserProcessCreated() {
        int pid = prefs().getInt(PREF_WINDOW_PID, 0);
        if (pid == 0) return;
        if (lastWindowProcessQuit(pid, prefs().getLong(PREF_WINDOW_TIME, 0))) markQuit();
        prefs().edit().remove(PREF_WINDOW_PID).remove(PREF_WINDOW_TIME).apply();
    }

    /**
     * Whether {@code window}, a tabbed window opening now, opens without the last session's tabs.
     * The tabs are all windows' tabs, so a window Android recreates ({@code recreated}), or one
     * opening while another window is open, keeps them. {@code windowNames} are the class names
     * of the tabbed windows' activities and aliases.
     */
    public static boolean shouldCloseTabs(
            Activity window, boolean recreated, Set<String> windowNames) {
        boolean quit = prefs().getBoolean(PREF_QUIT_REQUESTED, false);
        if (!sStarted) {
            sStarted = true;
            // Exit in the menu, the keyboard's quit and chrome://quit end here; a restart doesn't.
            ApplicationLifetime.addObserver(
                    restart -> {
                        if (restart) {
                            sRestarting = true;
                        } else {
                            markQuit();
                        }
                    });
            prefs().edit()
                    .putInt(PREF_WINDOW_PID, Process.myPid())
                    .putLong(PREF_WINDOW_TIME, System.currentTimeMillis())
                    .apply();
        }
        prefs().edit().remove(PREF_QUIT_REQUESTED).apply();

        // A swipe from Recents while the window is still shown, as Recents shows the last app,
        // finishes the window but leaves the process running. Chromium's MultiInstanceManager
        // also takes a finishing window for the user's closing it.
        sWindows++;
        ApplicationStatus.registerStateListenerForActivity(
                (activity, state) -> {
                    if (state != ActivityState.DESTROYED) return;
                    sWindows--;
                    if (sWindows == 0 && activity.isFinishing() && !sRestarting) markQuit();
                },
                window);

        if (!quit || recreated || !prefs().getBoolean(PREF_CLOSE_TABS, false)) return false;
        return !otherWindowOpen(window.getTaskId(), windowNames);
    }

    /**
     * Whether Android ended process {@code pid}, which opened a window at {@code since}, at the
     * user's request.
     */
    private static boolean lastWindowProcessQuit(int pid, long since) {
        Context context = ContextUtils.getApplicationContext();
        ActivityManager am = context.getSystemService(ActivityManager.class);
        if (am == null) return false;
        // The process's record is the first of its pid after it opened a window: a later
        // process may have had the pid. Android lists the newest first.
        ApplicationExitInfo end = null;
        for (ApplicationExitInfo exit :
                am.getHistoricalProcessExitReasons(context.getPackageName(), pid, 0)) {
            if (exit.getTimestamp() > since) end = exit;
        }
        if (end == null) return false;
        // A swipe from Recents ends the process as "remove task": REASON_USER_REQUESTED, or
        // REASON_OTHER for a process busy at the swipe.
        String description = end.getDescription();
        if (description != null && description.contains("remove task")) return true;
        // A force stop is REASON_USER_REQUESTED, and so is an update of the app on Android 12 and
        // 13: it counts only when the app wasn't updated since the window opened.
        return end.getReason() == ApplicationExitInfo.REASON_USER_REQUESTED
                && PackageUtils.getApplicationPackageInfo(0).lastUpdateTime < since;
    }

    /**
     * Whether a window other than the one in task {@code taskId} is open: its task in Recents
     * still has activities, alive or kept for Android to recreate. {@code windowNames} are the
     * class names a window's task can start with.
     */
    private static boolean otherWindowOpen(int taskId, Set<String> windowNames) {
        ActivityManager am =
                ContextUtils.getApplicationContext().getSystemService(ActivityManager.class);
        try {
            for (ActivityManager.AppTask appTask : am.getAppTasks()) {
                ActivityManager.RecentTaskInfo task = appTask.getTaskInfo();
                ComponentName base = task.baseIntent.getComponent();
                if (task.taskId != taskId
                        && task.numActivities > 0
                        && base != null
                        && windowNames.contains(base.getClassName())) {
                    return true;
                }
            }
        } catch (RuntimeException e) {
            // A task went away meanwhile, or Android failed: a window may be open, keep the tabs.
            return true;
        }
        return false;
    }

    /** Adds the switch to Privacy's {@code group}, with {@code order}. */
    public static void addSwitchTo(PreferenceGroup group, int order) {
        ChromeSwitchPreference toggle = new ChromeSwitchPreference(group.getContext());
        toggle.setKey(PREF_CLOSE_TABS);
        toggle.setOrder(order);
        toggle.setTitle("Close tabs on exit");
        toggle.setSummary(
                "When you choose Exit in the menu or swipe the browser away from recent apps."
                        + " Not when Android closes it in the background.");
        toggle.setChecked(prefs().getBoolean(PREF_CLOSE_TABS, false));
        toggle.setOnPreferenceChangeListener(
                (pref, value) -> {
                    prefs().edit().putBoolean(PREF_CLOSE_TABS, (Boolean) value).apply();
                    return true;
                });
        group.addPreference(toggle);
    }
}
