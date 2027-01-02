# tennessine

tennessine is Chromium for Android with [Helium](https://github.com/imputnet/helium)'s cross-platform core and Chromium's desktop extension support, fitted to phones. It adds a configurable toolbar, uBlock Origin (built in), Chrome extensions, Firefox-compatible Sync, tab containers, and switches that stop saving history. Its desktop sibling is [oganesson](https://github.com/zakius/oganesson), and the code the two share is in [dubna](https://github.com/zakius/dubna).

> **Highly volatile.** This is a personal project. Features change or disappear without notice, some may misbehave, updates can break things, and development may stop at any moment. Use it knowing that.

## What it's for

tennessine is meant to be complete for the way the maintainer uses it. It does not try to do everything. Vivaldi tries to do too much, and some of its features never work well.

Where an extension does the job well, the job stays with the extension. Content blocking is uBlock Origin, the state of the art, in the build Helium maintains, built in as Helium builds it. Other Chrome extensions run on the extension support Chromium builds for desktop Android, with their buttons and popups fitted to a phone (`patches/tennessine/extensions-phone.patch`). The browser builds natively only what an extension can't do:

- A toolbar laid out as you like, and a layout that follows the address bar: put it at the bottom, and the menu, suggestions and tab switcher run up from it, for one-handed use.
- Page zoom that follows Android's font size.
- A list-mode tab switcher and the full URL in the address bar, as [Cromite](https://github.com/uazo/cromite) has them.
- Firefox-compatible Sync. It works best with a self-hosted sync server.
- Containers: separate cookies and site data for the tabs of each container, as Firefox has, with rules that open chosen sites in a container. Shared with oganesson.
- Switches that stop saving history, and one that closes the tabs when you quit.
- Autoplay control with Firefox's three choices, and video that keeps playing in the background. Autoplay is shared with oganesson.
- Installed web apps send links that leave the app to your default browser, with per-app scope rules in Settings → Web apps, shared with oganesson.

tennessine is not privacy-paranoid. It keeps features that some privacy-focused browsers remove, because they are useful: the built-in password manager, Sync, and Google among the search engines. Each one is yours to skip. DuckDuckGo is the default search engine, Sync stays off until you sign in, and saving passwords can be turned off in settings. If you don't trust a feature, don't use it.

[docs/patch-decisions.md](docs/patch-decisions.md) explains why each patch is in or out.

## The name

Tennessine (Ts, element 117) was picked only because it is the neighbour of oganesson (118), the element its desktop sibling [oganesson](https://github.com/zakius/oganesson) is named after. Tennessine is named after Tennessee. It was first made in 2010 at the Joint Institute for Nuclear Research in Dubna, with Oak Ridge National Laboratory and other American labs. Oganesson was first made there too, in 2002, with Lawrence Livermore National Laboratory. That is a coincidence, and it gave the shared repo, [dubna](https://github.com/zakius/dubna), its name.

The icon is tennessine's outer electron shell: 7 electrons, with room for an 8th. oganesson, the next element, fills it. `tools/app_icon.py` draws it. Settings → App icon has other colours and 1-bit black and white versions.

## Install

Add this F-Droid repository in F-Droid or Obtainium:

```
https://packages.zakius.xyz/fdroid/repo
```

Fingerprint:

```
A40055F0D1CF2D8B22F0DCD2CE8B874DB15352E5B6DC262C3B4FEA9FD46ADFBE
```

After the store installs the app for the first time, it installs updates in the background, provided the store's battery use is unrestricted.

## Layout

| Path | What |
|---|---|
| `helium/` | Submodule at a Helium tag, which sets the Chromium version (`helium/chromium_version.txt`). `patches/series` applies its cross-platform core: de-Googling, Manifest V2, search engines, its services, which dubna's browser traffic directs, and uBlock Origin's CNAME uncloaking. Its desktop UI and settings stay out. |
| `dubna/` | Submodule: [dubna](https://github.com/zakius/dubna), what tennessine shares with oganesson. That is Firefox-compatible Sync (C++, strings, translations, Rust library), no saved history, tab containers, the Autoplay setting, the hardening opt-ins, and the update policy that keeps both browsers on one Chromium milestone. The Android side of it is here: `src/chrome/browser/firefox_sync/platform/` (dubna's `firefox_sync_platform.h`) and `android/` (the settings screen), and `src/chrome/browser/containers/platform/` and `android/` for containers. |
| `patches/series` | Every patch, Helium's, dubna's and ours, in order. Paths are relative to the repo root. |
| `src/` | New files copied over the tree, after `dubna/src/`. |
| `tennessine.py` | Every command: `apply`, `check`, `refresh`, `upstream`, `build`, `test`, `publish`. Run it without arguments for help. |

## Build

`./tennessine.py build` builds an arm64 APK in an Ubuntu container (docker, `tools/container-build.sh`). It checks out and syncs Chromium, applies the patches, compiles, and signs the APK with the key in `~/.local/share/tennessine-signing`. Every update must be signed with that key.

```sh
./tennessine.py build             # the arm64 APK
./tennessine.py build x64         # the emulator's x86_64 APK
./tennessine.py build --release   # the arm64 APK compressed with Zopfli, as the release workflow builds it
```

The APKs go to `work/build/tennessine/chromium/src/out/release/`. `tools/xpi_install_test.py` installs a test add-on from a downloaded `.xpi` on the emulator, with the x86_64 APK installed there, also with the install prompt's technical data checkbox on and off, `tools/firefox_add_ons_test.py` checks Firefox add-ons' `management` API, page action buttons in the address bar, pinned tabs moved to another window, and that each tab keeps its own zoom while an add-on has turned `zoomSiteSpecific` off, `tools/firefox_android_apis_test.py` checks that Firefox add-ons get Firefox for Android's `tabs.autoDiscardable`, blank new tab and native messaging permission while Chrome extensions keep Chromium's, `tools/firefox_options_screen_test.py` checks that a Firefox add-on's options page opens in its own screen, which shows only that add-on's pages under its name, and that back returns to the untouched page, while `open_in_tab` and Chrome extensions open theirs in a tab, `tools/xpi_android_listing_test.py` checks with a stand-in for addons.mozilla.org that only the add-ons it lists for Firefox for Android install, `tools/xpi_update_permissions_test.py` checks with the same stand-in that an update that needs more permissions leaves the old version on until the user allows them, `tools/home_page_test.py` checks that Firefox add-ons read the home page set in Settings, `tools/multi_account_containers_test.py` installs Multi-Account Containers from a stand-in for its page on addons.mozilla.org (the .xpi itself comes from there) and makes, uses and deletes a container in its popup, and `tools/amo_user_agent_test.py` checks that addons.mozilla.org gets Firefox for Android's user agent there, with "Desktop site" off and on. `tools/page_width_test.py` checks that a page's width is a whole number of CSS pixels there at a font scale other than 1.0, so it never falls between a site's breakpoints. `tools/app_links_test.py` checks that a script's push or link click in a new window of an installed web app stays in the app, after a touch scroll too, and that a tap on a link out of its scope opens the default browser. `tools/traffic_test.py` checks from a net log, and from every connection the browser's uid opens, what a fresh profile contacts by itself, before setup is finished, with browser traffic's defaults, with Shut in before and after "Update uBlock Origin's filter lists", and through a stand-in for helium-services, and that uBlock Origin blocks a test ad in each ([patch-decisions.md](docs/patch-decisions.md#what-the-browser-downloads-by-itself)). `tools/ublock_test.py` checks that the built-in uBlock Origin runs, shows once in chrome://extensions as installed by default, can't be removed, stays off after a restart, that its prefs' earlier `tennessine.` names move to the shared ones, that it hides an ad which a script adds to a page, and that the next page's blocked frames reuse their process; given the APK of a build that downloaded it and the new one, it checks the update from that copy too. `tools/ublock_firefox_test.py` checks that the built-in uBlock Origin gets what it gets in Firefox (CNAME uncloaking, filters by IP address, HTML and response body filters, WebAssembly, "Disable pre-fetching", and the first requests of a restored tab and of an incognito tab), as oganesson's `tools/e2e/test_ubo_firefox.py` does on the desktop. `tools/setup_test.py` finishes setup in each of its three ways, and checks where a link from another app opens, also while a policy turns incognito off, with incognito in a tab or, as on a large screen, in its own window, that after Restart now on its hardening page it opens there again, that a choice made on its own settings screen (search engine, theme, address bar) shows in setup on the way back, and that Make default makes it Android's default browser. `tools/privacy_test.py` checks that Accept-Language names only the first language, that another origin gets only the origin as referrer, that WebRTC connects two peer connections in a page by default with `.local` host candidates, and gives none with the opt-in that hides the address, that the Global Privacy Control opt-in sends its signal, that metrics, network prediction, link pings, Safe Browsing and the privacy sandbox's ad APIs are off, and that pages have speech recognition. `tools/hardening_test.py` turns every hardening switch on and off and checks what pages see. `tools/drm_test.py` checks that under browser traffic's DRM row at Automatic a page gets Widevine with no prompt, and at On request asks first in Chromium's protected content prompt, with no answer until the user chooses. `tools/autoplay_test.py` checks the Autoplay choices, a tap in the page and a site exception; `tools/background_playback_test.py` that a video with sound plays on with the app in the background and with the screen off (both make their video with ffmpeg); `tools/close_tabs_on_exit_test.py` that Exit and a swipe from Recents close the tabs with the switch on, and a crash or a kill in the background keep them. `tools/off_store_install_test.py` installs test extensions from stand-ins for Opera's and Edge's add-on stores, Edge's from its package URL through HTTPS-First mode's warning about its CDN and from its store's Get button, and from an extension's download, also while a test app's overlay covers the install prompt (`tools/overlay_app.py`, built with the Chromium tree's JDK and SDK), and checks that one from another site doesn't install; `tools/toolbar_extensions_test.py` checks that five pinned extensions leave the location bar room on the toolbar, in portrait and landscape; `tools/extensions_test.py` checks SharedArrayBuffer in an extension, an extension's search engine, home page and new tab page, the last after a restart, and a split mode extension's incognito background page while incognito tabs close and open again. `tools/long_press_test.py` checks that a long press on a link, also in a frame, gives an extension's content script one trusted `mousedown` before the menu opens and the page none, that a tap still gives both the usual events, and that uBlock Origin's "Block element…" on a link picks that link. `tools/open_pdf_test.py` checks that Android offers the browser for another app's PDF and that the browser shows it. `tools/firefox_tests.py` runs Firefox for Android's own WebExtensions tests, ported in `tools/firefox/`, and scores them (dubna's [webextensions/README.md](https://github.com/zakius/dubna/blob/main/webextensions/README.md#test-score)); `test` leaves it out, because a port fails until the browser has what it tests. `./tennessine.py test` installs the x86_64 APK on the emulator (AVD `tennessine` as `emulator-5554`, or the emulator `ANDROID_SERIAL` names, never a phone on USB, also for a test run on its own; started when it isn't running and stopped again, on the host's GPU when there is a local X display and a GPU render node, and on SwiftShader otherwise), marks setup finished in the profile on it, and runs these tests one after another; when the emulator it started crashes at boot, during the install or during a test, it starts it again, puts back the profile a test saved, and runs that test once more. It exits 1 when any fails. With two emulators running, `ANDROID_SERIAL` picks one and `DEVTOOLS_PORT` gives it a host port for DevTools other than the default 9333. `post-sync.sh` runs inside the container after gclient sync: the app icon, the `v8-version.h` change below, `tools/name_substitution.py`, which makes the strings say tennessine where Chromium's say Chrome or Chromium (Helium's name substitution, which keeps the translations), and `tools/domain_substitution.py`, Helium's domain substitution with Android's Java added.

Builds stay incremental, in one tree for both APKs (`work/build`), moved forward to each new Chromium: arm64 compiles in `out/Default`, x86_64 in `out/x64`. The tree is prepared again only when something preparing reads has changed (`build_inputs` in `tennessine.py`, recorded in `work/build/prepared.json`); a change to `src/` alone, other than its strings, is copied into the tree. gclient syncs again only when the Chromium version, `DEPS` or `.gclient` change. Preparing the tree again gives each file whose content is what its last build compiled its old time back (`tools/keep_mtimes.py`), so a patch edit recompiles only what it changes. Within a milestone the arm64 build keeps the PGO profile of the milestone's first build (`pinned_pgo_profile` in `tools/container-build.sh`, a copy in `out/pgo`): Chromium ships a new profile with each release, and every compile reads it. `post-sync.sh` takes `v8-version.h` out of `v8.h`, so a new V8 patch level recompiles only the few files that read it. The build log has the time each step starts.

Each arm64 build's versionCode is 10^9 plus the minutes from 2026-01-01 to its commit's time (`version_code` in `tennessine.py`). Each commit's APK therefore updates the last one, and the release of a commit already built for development compiles nothing again. The x86_64 APK, for the emulator only, always has the same one.

## Updating

`./tennessine.py upstream` lists what is new upstream. It prints nothing when every submodule is current. dubna's [update policy](https://github.com/zakius/dubna#update-policy) says when to update: a new release in the milestone at once, a new milestone only when oganesson's upstream has it too, and a fix for an exploit in the wild at once.

1. Move Helium to the new tag. Helium's tags follow Chromium stable, and oganesson moves to the same one. Read what changed in the patches `patches/series` takes from it.
   ```sh
   git -C helium fetch --tags && git -C helium checkout <tag>
   ```
2. Run `./tennessine.py check`. It applies everything to a shallow checkout of the new version in `work/chromium/src` and lists what fails. After the first fetch, this takes about 30 seconds.
3. For each failure, run `./tennessine.py check --stop`, then refresh the patch from `work/chromium/src`. Refresh applies the patch itself, so don't apply it there first: a patch refreshed over itself comes out mostly deleting itself. `work/` may be a link to another checkout's, where `../../../` leads elsewhere, so name the checkout in full:
   ```sh
   <checkout>/tennessine.py refresh <checkout>/<patch>
   ```
   Read every hunk it reports with fuzz, because fuzz can put a hunk inside the wrong `#if` or in the middle of an expression. Fix those hunks in the tree and take the fix into the patch with `<checkout>/tennessine.py refresh <checkout>/<patch> <file>`.
4. Run `./tennessine.py build`, install the APK, and commit.

To take shared fixes (Firefox-compatible Sync, no saved history), run `git -C dubna pull`, then `./tennessine.py check`.

An update must never need the user to clear the app's data. Before a release that changes what the browser stores, install it over the previous release on the emulator and check that the data comes through.

## Releasing

A merge to main only merges. To release, push a tag whose name starts with `release-` on a commit of main (dubna's [Releases](https://github.com/zakius/dubna#releases) has the command), or start `.github/workflows/release.yml` by hand. The workflow releases main's tip: it builds the x86_64 APK and runs `./tennessine.py test --parallel` on it (traffic on emulator-5576, the other suites on emulator-5578, each with a disposable copy of the tennessine AVD), then builds the arm64 APK of the same commit, publishes and posts a [GitHub release](https://github.com/zakius/tennessine/releases) with the APK and notes from the commits, on the build machine's runner.

`./tennessine.py publish` publishes the APK in the F-Droid repository listed under [Install](#install). The repository's index signing key is in `~/.local/share/tennessine-fdroid`.

> **Back up both keys.** The APK key (`~/.local/share/tennessine-signing`) and the index key (`~/.local/share/tennessine-fdroid`) exist only on the build machine. If the APK key is lost, installed copies can't update.

## Docs

[Patch decisions](docs/patch-decisions.md): why each patch is in or out. [Containers](docs/containers.md): how tabs get into containers on Android, and the hooks.

## License

tennessine is GPL-3.0 (`LICENSE`). Its own code carries a GPL-2.0-or-later or Chromium's BSD-style header, dubna is GPL-2.0 or GPL-3.0 at your option and is used under GPL-3.0, Helium's patches and the Bromite one it carries are GPL-3.0, and Chromium and ungoogled-chromium are BSD-licensed. No GPL-2.0-only code is built in: none of Vanadium's or Titanium's. The list-mode tab switcher and the full URL are Cromite's ideas in our own code.

uBlock Origin (GPL-3.0) is built in as Helium builds it: `./tennessine.py apply` unpacks the release Helium pins in `helium/deps.ini` (from [imputnet/uBlock](https://github.com/imputnet/uBlock), checked against its SHA-256) into `third_party/ublock`, and Helium's patches make it a component extension, so it follows Helium's tag. It was kept as a separate download, installed on first run, to be safe while tennessine was GPL-2.0-only; it is built in since the move to GPL-3.0. Its CNAME uncloaking uses Helium's DNS API (`helium/patches/helium/core/ublock-dns-uncloaking.patch`).
