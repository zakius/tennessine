#!/bin/bash
# Runs inside the build container (tennessine.py build), in the scratch copy /build/tennessine.
# One Chromium tree for both APKs: out/Default for arm64, out/x64 (MODE=x64) for the emulator's
# x86_64. PREPARE=1 when the tree isn't prepared for these inputs (tennessine.py compares them
# with the tree's .tennessine-prepared.json); otherwise tennessine.py has copied in any changed
# src/ file.
# VERSION is Chromium's version, VERSION_CODE the APK's versionCode, RELEASE=1 compresses it
# with Zopfli. /keys holds the signing key.
set -e
: "${VERSION:?tennessine.py passes the Chromium version}"
# The published APKs' signing key (tennessine.py mounts it): a new one would make every
# installed copy refuse the update.
[ -f /keys/test.jks ] && [ -f /keys/local.properties ] || { echo "no signing key in /keys" >&2; exit 1; }
git config --global user.name tennessine-build
git config --global user.email build@localhost
SCRIPT_DIR=$PWD
# The time each step starts, for finding where a slow build spends it.
step() { echo "[$(date +%T)] $*"; }
[ -d depot_tools ] || git clone -q --depth 1 https://chromium.googlesource.com/chromium/tools/depot_tools.git
[ -f depot_tools/python3_bin_reldir.txt ] || (cd depot_tools && ./ensure_bootstrap)
export PATH="$PWD/depot_tools:$PATH"
# vpython's environments (gclient's hooks use them) stay with the tree: in the home folder they
# would go with the container, and each prepare would install them again.
export VPYTHON_VIRTUALENV_ROOT=/build/vpython-root

# Deflates compressed APK entries (native libs included) at level $3 (default 9; 11 is Zopfli),
# zipaligns for stored entries, and signs with the release keystore mounted at /keys.
sign_apk() {
  local in_apk=$1 out_apk=$2 level=${3:-9}
  local apksigner build_tools
  apksigner=$(find "$ANDROID_HOME/build-tools" -name apksigner | sort | tail -n 1)
  build_tools=$(dirname "$apksigner")
  # shellcheck disable=SC1091
  source /keys/local.properties
  python3 "$SCRIPT_DIR/tools/repack_apk.py" "$in_apk" "$in_apk.repacked" "$level"
  "$build_tools/zipalign" -f 4 "$in_apk.repacked" "$in_apk.aligned"
  rm -f "$in_apk.repacked"
  "$apksigner" sign -verbose -ks /keys/test.jks \
    --ks-pass "pass:$storePassword" --key-pass "pass:$keyPassword" \
    --ks-key-alias "$keyAlias" --out "$out_apk" "$in_apk.aligned"
  rm -f "$in_apk.aligned"
}

# Compiles our C++ files' objects in $1 (dubna/tools/ours.py), all of them even after an
# error, so the build stops on one of ours minutes in instead of hours. Run in chromium/src.
build_ours() {
  local ours
  ours=$(python3 "$SCRIPT_DIR/dubna/tools/ours.py" "$1" "$SCRIPT_DIR/dubna/src" "$SCRIPT_DIR/src" \
    $(sed "/^#/d;/^$/d;s|^|$SCRIPT_DIR/|" "$SCRIPT_DIR/patches/series")) || return 1
  [ -z "$ours" ] || autoninja ${JOBS:+-j $JOBS} -C "$1" -k 0 $ours
}

# The checkouts of gclient's dependencies in the tree in the current directory (or in $1): the
# gitlinks of its HEAD that have one, and theirs in turn. Domain substitution edits nested ones
# too (dawn's third_party/EGL-Registry/src), and gclient sync stops on their changes.
dependencies() {
  local top=${1:-$PWD}
  git -C "$top" ls-tree -r HEAD | awk '$2 == "commit" { print $4 }' | while read -r dep; do
    if [ -e "$top/$dep/.git" ]; then
      echo "$top/$dep"
      dependencies "$top/$dep"
    fi
  done
}

# Back to the Chromium tag (a previous prepare left the tree patched), the patches, gclient's
# dependencies and hooks, and post-sync.sh. Ignored files (gclient dependencies, out/) stay, so
# the sync and the compile resume from where they were. Files whose content comes out as at the
# last prepare get their old time back (tools/keep_mtimes.py), so only what changed recompiles.
prepare() {
  local keep="python3 $SCRIPT_DIR/tools/keep_mtimes.py" state=/build/file-times.json
  mkdir -p chromium/src
  cd chromium/src
  if [ -d .git ]; then
    # First, so that no build takes a tree that a stopped prepare left half reset for a prepared one.
    rm -f .tennessine-prepared.json
    # A record left by a prepare that was stopped is from the last tree that built. Recording the
    # half-prepared tree over it would lose the times, and the next build recompile everything.
    if [ ! -f $state ]; then
      step "prepare: record file times"
      $keep save $state.part $PWD $(dependencies)
      mv $state.part $state
    fi
    step "prepare: reset the tree"
    git am --abort 2>/dev/null || true
    # gclient dependencies that patches, post-sync.sh or domain substitution edit, so that
    # gclient sync can move them.
    for dep in $(dependencies); do git -C $dep checkout -q -- .; done
    git reset -q --hard
    git clean -qfd
  else
    git init -q
    git remote add origin https://chromium.googlesource.com/chromium/src.git
  fi
  step "prepare: fetch and check out $VERSION"
  git fetch -q --depth 1 origin +refs/tags/$VERSION:chromium_$VERSION
  # A gclient dependency that the new version keeps in its own tree (Chromium 158's
  # third_party/libsync/src) is still a checkout of its own here, in the way of the checkout.
  if git rev-parse -q --verify HEAD > /dev/null; then
    git ls-tree -r HEAD | awk '$2 == "commit" { print $4 }' | while read -r dep; do
      if [ "$(git cat-file -t "$VERSION:$dep" 2>/dev/null)" = tree ]; then rm -rf "$dep"; fi
    done
  fi
  git checkout -q $VERSION
  cp $SCRIPT_DIR/.gclient ../.gclient
  step "prepare: gclient sync"
  # gclient sync before applying patches so subprojects (search_engines_data) are present and clean.
  local synced
  synced=$(cat "$SCRIPT_DIR/.gclient" DEPS | sha256sum | cut -d' ' -f1)
  if [ "$(cat /build/synced 2>/dev/null)" != "$synced" ]; then
    rm -f /build/synced
    gclient sync -D --no-history --nohooks
    echo "$synced" > /build/synced
  fi
  step "prepare: apply the patches"
  python3 $SCRIPT_DIR/tennessine.py apply
  step "prepare: gclient runhooks"
  gclient runhooks
  # The image has the dependencies of the install-build-deps it was made with.
  cmp -s /tmp/deps/install-build-deps.py build/install-build-deps.py || ./build/install-build-deps.sh --no-prompt
  step "prepare: post-sync.sh"
  source $SCRIPT_DIR/post-sync.sh
  step "prepare: restore file times"
  $keep restore $state $PWD $(dependencies)
  rm -f $state
  mv /build/prepared.json.new .tennessine-prepared.json
  cd $SCRIPT_DIR
}

# The arm64 build's PGO profile, which every compile reads. Chromium ships a new one with each
# release (a CIPD package, chrome/build/android-arm64.orderfile.txt), so each release rebuilt
# everything. A milestone keeps the profile of its first build here: a copy in out/pgo, which
# no prepare cleans, with its old time. Prints the GN argument that points at it. The x64
# build's profile already stays the same within a milestone.
pinned_pgo_profile() {
  [ "$CPU" = arm64 ] || return 0
  local pin=out/pgo/arm64-${VERSION%%.*}.profdata
  if [ ! -f $pin ]; then
    mkdir -p out/pgo
    # Under another name first: a copy stopped midway is never taken as whole.
    cp -p chrome/android/orderfiles/arm64/pgo_profile.arm64.profdata $pin.part
    mv $pin.part $pin
  fi
  echo "pgo_data_path = \"//$pin\""
}

[ -z "$PREPARE" ] || prepare
cd chromium/src
OUT=out/Default ABI=arm64-v8a LIB=tennessine/sync_lib CPU=arm64
[ "$MODE" = x64 ] && OUT=out/x64 ABI=x86_64 LIB=tennessine/sync_lib/x64 CPU=x64
mkdir -p $OUT out/release
# Every older APK of this ABI too: publish takes the one arm64 APK in out/release.
rm -f out/release/*-$ABI.apk*
# args.gn changes only when its content does: a new time alone makes gn and parts of the build
# run again.
# args.gn's last line lacks its newline.
{ sed -e "s/^target_cpu = .*/target_cpu = \"$CPU\"/" -e '$a\' $SCRIPT_DIR/args.gn
  echo "android_override_version_code = \"$VERSION_CODE\""
  pinned_pgo_profile; } > $OUT/args.gn.new
if cmp -s $OUT/args.gn.new $OUT/args.gn; then rm $OUT/args.gn.new; else mv $OUT/args.gn.new $OUT/args.gn; fi
step "gn gen"
gn gen $OUT
step "Firefox Sync library"
$SCRIPT_DIR/tools/build-sync-lib.sh $LIB /build/sync-cache $CPU
step "our files"
build_ours $OUT
step "the APK"
autoninja ${JOBS:+-j $JOBS} -C $OUT chrome_public_apk
# Leave the declared output in place so Siso can reuse it on an unchanged build.
apk=$OUT/apks/ChromePublic.apk
# A GN argument nothing reads is only a warning: Chromium 159 dropped android_override_version_code,
# and the APKs had Chromium's code, lower than earlier releases' (patches/tennessine/version-code.patch).
aapt2=$(find third_party/android_sdk/public/build-tools -name aapt2 | sort | tail -n 1)
code=$($aapt2 dump badging "$apk" |
  sed -n "s/^package: .* versionCode='\([0-9]*\)'.*/\1/p")
if [ "$code" != "$VERSION_CODE" ]; then
  echo "container-build.sh: the APK's versionCode is $code, not $VERSION_CODE" >&2
  exit 1
fi
export PATH=$PWD/third_party/jdk/current/bin/:$PATH ANDROID_HOME=$PWD/third_party/android_sdk/public
step "repack and sign"
sign_apk "$apk" out/release/$VERSION-$ABI.apk ${RELEASE:+11}
step "done"
