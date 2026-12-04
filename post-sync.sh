#!/bin/bash
# Steps that need gclient's dependencies, sourced by tools/container-build.sh after the sync.
# Everything else is in patches/series.

# App icon: tennessine's (tools/app_icon.py), drawn over Chromium's base PNGs at their sizes.
# The other icons in Settings > App icon are in src/chrome/browser/app_icon.
mkdir -p chrome/android/java/res_chromium_base/drawable
cp "$SCRIPT_DIR/res/drawable/themed_app_icon.xml" chrome/android/java/res_chromium_base/drawable/themed_app_icon.xml
for icon in $(find chrome/android/java/res_chromium_base -type f -name '*.png'); do
  "$SCRIPT_DIR/res/icon.sh" "$icon"
done

# v8.h no longer pulls in v8-version.h, whose patch level changes with every Chromium release:
# through v8.h each release recompiled every file that uses V8 (thousands), though only V8's
# version.cc and the users of v8-version-string.h read the numbers, and they include it themselves
# (v8 is a gclient dependency).
sed -i '/^#include "v8-version.h"/d' v8/include/v8.h

# The strings say tennessine where Chromium's say Chrome or Chromium, translations too
# (tools/name_substitution.py, Helium's name substitution with our name).
python3 "$SCRIPT_DIR/tools/name_substitution.py" "$PWD" > /dev/null

# Domain substitution, as in Helium's build: Google's hosts and a few others in the code become
# blocked names under qjz9zk, in Helium's list of files and ours for Android's Java
# (tools/domain_substitution.py), so what the patches leave in place never reaches them.
python3 "$SCRIPT_DIR/tools/domain_substitution.py" apply "$PWD"
