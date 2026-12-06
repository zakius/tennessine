#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Says tennessine where Chromium's strings say Chrome or Chromium: "Set Chrome as your default
browser", "Customize and control Google Chrome", and where dubna's, shared with desktop
oganesson, say oganesson; and Password Manager, as Chromium calls it, where Android's strings
say Google Password Manager. Helium's name substitution
(helium/utils/name_substitution.py) rewrites the .grd and .grdp strings and moves their .xtb
translations to the new message IDs, so the translations stay; this gives it tennessine's name
and keeps chrome:// URLs and names that aren't the browser's. post-sync.sh runs it on the tree.

  name_substitution.py SRC
"""
import multiprocessing, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'helium/utils'))
import name_substitution  # noqa: E402
import name_substitution_utils as util  # noqa: E402

# Names with Chrome or Chromium in them that aren't the browser's.
KEEP = re.compile(r'Chrom(?:e|ium) (?:Root Program|Web ?[Ss]tore|Remote Desktop|Enterprise|OS\b)'
                  r'|The Chromium Authors|Chromium (?:open source|project)')


def replace_text(text):
    """Chrome, Chromium, Google Chrome and oganesson become tennessine, except in the names
    above, and Google Password Manager becomes Password Manager."""
    kept = []

    def keep(match):
        kept.append(match.group(0))
        return f'\0{len(kept) - 1}\0'

    text = KEEP.sub(keep, text)
    text, count = re.subn(r'(?:Google )?Chrom(?:e|ium)(?!\w)|\boganesson\b', 'tennessine', text)
    text, passwords = re.subn(r'Google Password Manager', 'Password Manager', text)
    count += passwords
    text = re.sub('\0(\\d+)\0', lambda m: kept[int(m.group(1))], text)
    return text, count > 0


def check():
    for before, after in [
            ('Set Chrome as your default browser', 'Set tennessine as your default browser'),
            ('Customize and control Google Chrome', 'Customize and control tennessine'),
            ("Chromium's settings", "tennessine's settings"),
            ('chrome://settings', 'chrome://settings'),
            ('Chrome Web Store', 'Chrome Web Store'), ('Chromium Web Store', 'Chromium Web Store'),
            ('Chrome Remote Desktop', 'Chrome Remote Desktop'), ('Chrome OS', 'Chrome OS'),
            ('ChromeOS', 'ChromeOS'), ('Chromebook', 'Chromebook'),
            ('Copyright 2026 The Chromium Authors', 'Copyright 2026 The Chromium Authors'),
            ('the Chromium open source project', 'the Chromium open source project'),
            ('Chrome and Chrome Web Store', 'tennessine and Chrome Web Store'),
            ('Saved to Google Password Manager', 'Saved to Password Manager'),
            ('Restart oganesson to play protected content.',
             'Restart tennessine to play protected content.')]:
        result = replace_text(before)[0]
        assert result == after, f'{before!r} -> {result!r}, not {after!r}'


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    util.replace_text = replace_text
    # Helium's pool workers must be forks, which have the replace_text above.
    multiprocessing.set_start_method('fork')
    check()
    src = Path(sys.argv[1])
    if not (src / 'OWNERS').exists():
        sys.exit(f'name_substitution: {src} is not a Chromium src folder')
    name_substitution.do_substitution(src, None, None, dry_run=False)
