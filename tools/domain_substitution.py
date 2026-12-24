#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Domain substitution, as Helium's build does it: Google's hosts and a few others in the code
become names under qjz9zk (helium/domain_regex.list), which the browser blocks
(block-trk-and-subdomains), so a request the patches leave in place fails. Chromium's network
stack fails it in the browser; Java's own fetchers (HttpURLConnection) only ask the system's
DNS for the name, which doesn't exist. Helium's list of files (helium/domain_substitution.list) skips Java, so Android's own
code is in ours, tools/domain_substitution_android.list.

  domain_substitution.py apply SRC    substitutes in the prepared tree SRC (post-sync.sh)
  domain_substitution.py update SRC   rewrites our list from SRC, a Chromium checkout at the
                                      version the helium submodule pins, without our patches

Our list is every Java and Kotlin file the regexes match, except files that must keep their
hosts: Chrome Web Store links (the extensions menu's, as Helium leaves extension_urls.cc), and
ExternalNavigationHandler.java, which hands Play Store links to the Play Store app. apply also
leaves out one file of Helium's list (SKIP).
"""
import os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELIUM = ROOT / 'helium'
OURS = ROOT / 'tools/domain_substitution_android.list'
KEEP = ('components/external_intents/android/java/src/org/chromium/components/external_intents/'
        'ExternalNavigationHandler.java',)
# Helium's list has the real-time URL allowlist's build check, which Android builds run and
# desktop ones don't: it looks for the hash of a host it names in the allowlist, which keeps the
# real hosts' hashes, so with the host substituted the build fails. And install-build-deps.py:
# build_image() in tennessine.py copies it from the tree as the last build left it, and a prepare
# runs it again when that copy differs from the reset tree's. With a substituted copy every
# prepare ran it, and with the build run as the user (docker's -u) its sudo failed.
SKIP = ('components/safe_browsing/content/resources/real_time_url_checks_allowlist/'
        'validation_utils.py',
        'build/install-build-deps.py')


def apply(src):
    # Helium's list has desktop files and dependencies an Android checkout lacks.
    names = (HELIUM / 'domain_substitution.list').read_text().split() + OURS.read_text().split()
    # Each once: two of the runs below must never rewrite the same file.
    names = [name for name in dict.fromkeys(names)
             if name not in SKIP and (Path(src) / name).is_file()]
    # Helium's script takes the files one after another, over a minute for all of them, with the
    # machine's builds lock held: so several runs of it, each with its share of the list.
    runs = min(16, os.cpu_count())
    with ThreadPoolExecutor(runs) as pool:
        list(pool.map(lambda i: substitute(src, names[i::runs]), range(runs)))


def substitute(src, names):
    with tempfile.NamedTemporaryFile('w', suffix='.list') as files:
        files.write(''.join(f'{name}\n' for name in names))
        files.flush()
        subprocess.run([sys.executable, str(HELIUM / 'utils/domain_substitution.py'), 'apply',
                        '-r', str(HELIUM / 'domain_regex.list'), '-f', files.name, str(src)],
                       check=True)


def update(src):
    regexes = [re.compile(line.split('#', 1)[0])
               for line in (HELIUM / 'domain_regex.list').read_text().splitlines() if line]
    names = subprocess.run(['git', '-C', str(src), 'ls-files', '--', '*.java', '*.kt'],
                           capture_output=True, text=True, check=True).stdout.split()
    listed = []
    for name in names:
        if name in KEEP:
            continue
        try:
            text = (Path(src) / name).read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        if 'chromewebstore.google.com' in text:
            continue
        if any(r.search(text) for r in regexes):
            listed.append(name)
    OURS.write_text(''.join(f'{name}\n' for name in listed))
    print(f'{len(listed)} files in {OURS.relative_to(ROOT)}')


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('apply', 'update'):
        sys.exit(__doc__)
    (apply if sys.argv[1] == 'apply' else update)(sys.argv[2])
