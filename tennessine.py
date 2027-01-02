#!/usr/bin/env python3
"""tennessine's commands. Stdlib only, Python 3.10.

apply [--stop]       prepares the Chromium tree in the current directory:
                     1. dubna/src/ (Firefox Sync, no saved history, containers: shared with
                        desktop), then src/, copied over the tree.
                     2. patches/series: paths from the repo root, so helium/ and dubna/
                        patches come from their submodules.
                     3. dubna's Polish translations of its strings.
                     --stop stops at the first failure, for refresh.
check [WORKDIR] [--stop] [--chromium-version BETA]
                     apply on a Chromium checkout at Helium's version, zero fuzz. The
                     checkout (default work/chromium/src) is shallow, one tag per version,
                     and reused; fix a failed patch in place there and refresh it.
refresh PATCH [FILE...]
                     in the tree: applies a patch that no longer applies cleanly with fuzz,
                     then rewrites it from the result, keeping its header comment. The tree
                     must hold everything before the patch and nothing after (check --stop).
                     Rejected hunks are left as *.rej. Fuzz can land a hunk in the wrong
                     place: read every hunk patch reports with fuzz, fix the tree, then take
                     the fix with FILE: rewrites FILE's part of PATCH from the tree's git
                     diff (only when no other patch edits FILE).
upstream             lists newer upstream tags (helium) and dubna commits; exits 1 when there
                     is one. Helium's tag pins uBlock Origin too (helium/deps.ini).
build [x64] [--release]
                     arm64 APK in a rootless Ubuntu container on a scratch copy in
                     work/build (tools/container-build.sh), signed with the key in
                     ~/.local/share/tennessine-signing. The tree is prepared again only when
                     what preparing reads changed; a change to src/ alone is copied in.
                     Output: work/build/tennessine/chromium/src/out/release/*.apk.
                     x64: the x86_64 APK for the emulator, whose ARM translation crashes
                     arm64 Chromium, from the same tree (out/x64).
                     --release: the APK compressed with Zopfli, for publishing (about
                     40 seconds more).
publish [APK]        puts the APK (default: the local build's arm64 one) in the F-Droid
                     repository, https://packages.zakius.xyz/fdroid/repo, whose downloads
                     come from the GitHub releases: the APK's must have it already. Then
                     purges the index from Cloudflare's cache (CLOUDFLARE_TOKEN_FILE).
test [APK]           the emulator tests, tools/*_test.py, on the emulator
                     (AVD tennessine, started when no device is attached and stopped again)
                     with APK installed first, default the local build's x86_64 APK (build
                     x64): the emulator's ARM translation crashes arm64 Chromium. Exits 1
                     when any test fails. With --parallel, on EMULATORS emulators at once.
version-code         prints the versionCode an arm64 build of the checkout's commit has.

LICENSING: GPL-3.0 (LICENSE). Chromium (BSD) with Helium's core patches (GPL-3.0; the
ungoogled-chromium and inox ones BSD, the Bromite one GPL-3.0), our own code (GPL-2.0-or-later
or BSD-style, as each file says) and dubna (GPL-2.0 or GPL-3.0, used under GPL-3.0). No
Vanadium or Titanium code is left.
uBlock Origin (GPL-3.0, Helium's build, pinned in helium/deps.ini) is built in as a component,
as Helium builds it in; apply unpacks it into third_party/ublock.
"""
import fcntl
import configparser, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(*args, **kw):
    return subprocess.run(args, check=True, **kw)


def chromium_version():
    """Chromium's version, from the pinned helium submodule's chromium_version.txt."""
    return (ROOT / 'helium/chromium_version.txt').read_text().strip()


# The downloads of Helium's deps.ini that our patches build: uBlock Origin, which Helium's
# ublock-setup-sources builds in as a component.
HELIUM_DEPS = ('ublock_origin',)


def copy_if_changed(src, dst):
    """Copies a file whose content differs, with the time of the copy: a source's own older
    time would leave outputs that another checkout's build made from it looking up to date."""
    if not (os.path.isfile(dst) and Path(src).read_bytes() == Path(dst).read_bytes()):
        shutil.copyfile(src, dst)
    shutil.copymode(src, dst)
    return dst


def unpack_helium_deps(tree):
    """Unpacks HELIUM_DEPS into the tree as Helium's build does, each download checked against
    deps.ini's SHA-256 and kept in work/downloads."""
    ini = configparser.ConfigParser()
    ini.read(ROOT / 'helium/deps.ini')
    for name in HELIUM_DEPS:
        dep = ini[name]
        zip_path = ROOT / 'work/downloads' / dep['download_filename']
        if not zip_path.is_file() or digest(zip_path) != dep['sha256']:
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            part = zip_path.with_name(zip_path.name + '.part')
            urllib.request.urlretrieve(dep['url'], part)
            if digest(part) != dep['sha256']:
                sys.exit(f'tennessine: {dep["url"]} does not match its SHA-256 in helium/deps.ini')
            part.rename(zip_path)
        out = tree / dep['output_path']
        shutil.rmtree(out, ignore_errors=True)
        prefix = dep.get('strip_leading_dirs', '').strip('/') + '/'
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                name = info.filename.removeprefix(prefix)
                if info.is_dir() or name == info.filename or '..' in Path(name).parts:
                    continue
                (out / name).parent.mkdir(parents=True, exist_ok=True)
                (out / name).write_bytes(archive.read(info))
        print(f'ok    {dep["output_path"]} from {dep["download_filename"]}')


def apply(stop=False):
    tree = Path.cwd()
    # Before Helium's chromium/ folder: unpacking a download replaces its output folder, and
    # chromium/ adds files to one (third_party/ublock/BUILD.gn), as in Helium's build.
    unpack_helium_deps(tree)
    # Helium's new files are in its chromium/ folder (since Helium 0.22.7), which its patches
    # edit as files of the tree: Helium's utils/patches.py copies them in first.
    for top in (ROOT / 'helium/chromium', ROOT / 'dubna/src', ROOT / 'src'):
        shutil.copytree(top, tree, dirs_exist_ok=True, copy_function=copy_if_changed)

    patches = []
    for line in (ROOT / 'patches/series').read_text().splitlines():
        if line and not line.startswith('#'):
            patches.append((line, (ROOT / line).read_text()))

    failed = False
    for name, text in patches:
        result = subprocess.run(['git', 'apply', '--whitespace=nowarn'], input=text, text=True,
                                capture_output=True)
        if result.returncode == 0:
            print(f'ok    {name}')
            continue
        print(f'FAIL  {name}')
        print(''.join(f'      {line}\n' for line in (result.stdout + result.stderr).splitlines()),
              end='')
        failed = True
        if stop:
            return 1
    # dubna's translations of its strings, after the patches add the grdp.
    sys.stdout.flush()
    if subprocess.run([sys.executable, str(ROOT / 'dubna/tools/translate.py'), str(tree),
                       str(ROOT / 'dubna')]).returncode:
        failed = True
    return 1 if failed else 0


def check(workdir, stop, beta=None):
    version = beta or chromium_version()
    src = Path(workdir or ROOT / 'work/chromium') / 'src'
    src.mkdir(parents=True, exist_ok=True)
    git = lambda *args, **kw: subprocess.run(['git', '-C', str(src), *args], **kw)
    if not (src / '.git').is_dir():
        git('init', '-q', check=True)
        git('remote', 'add', 'origin', 'https://chromium.googlesource.com/chromium/src.git',
            check=True)
    if git('rev-parse', '-q', '--verify', f'refs/tags/{version}', capture_output=True).returncode:
        git('fetch', '-q', '--depth=1', 'origin', f'refs/tags/{version}:refs/tags/{version}',
            check=True)
    git('checkout', '-q', '-f', f'refs/tags/{version}', check=True)
    git('clean', '-qfd', check=True)
    # gclient dependencies that patches edit: Helium's search patches (search_engines_data) and
    # block-requests (devtools-frontend), and dubna's firefox-add-ons (v8).
    deps_text = (src / 'DEPS').read_text()
    for dep in ('third_party/search_engines_data/resources', 'third_party/devtools-frontend/src',
                'v8'):
        m = re.search(rf"'src/{re.escape(dep)}':\s*Var\('chromium_git'\)\s*\+\s*'([^']+)'\s*\+\s*'@'"
                      rf"\s*\+\s*(?:'([0-9a-f]+)'|Var\('(\w+)'\))", deps_text)
        if not m:
            continue
        commit = m[2] or re.search(rf"'{m[3]}':\s*'([0-9a-f]+)'", deps_text)[1]
        dep_dir = src / dep
        dep_dir.mkdir(parents=True, exist_ok=True)
        dep_git = lambda *args, **kw: subprocess.run(['git', '-C', str(dep_dir), *args], **kw)
        if not (dep_dir / '.git').is_dir():
            dep_git('init', '-q', check=True)
            dep_git('remote', 'add', 'origin', f'https://chromium.googlesource.com{m[1]}', check=True)
        if dep_git('cat-file', '-e', f'{commit}^{{commit}}', capture_output=True).returncode:
            dep_git('fetch', '-q', '--depth=1', 'origin', commit, check=True)
        dep_git('checkout', '-q', '-f', commit, check=True)
        dep_git('clean', '-qfd', check=True)
    os.chdir(src)
    code = apply(stop)
    milestone = (ROOT / 'dubna/milestone.txt').read_text().strip()
    if not beta and version.split('.')[0] != milestone:
        print(f'WARN  Chromium {version} is not on milestone {milestone} of dubna/milestone.txt; '
              'only an exploit in the wild allows that')
    return code


def section_span(text, name):
    """(start, end) of name's section in a patch."""
    f = re.escape(name)
    start = re.compile(rf'^(diff --git a/{f} b/{f}\n(index .*\n)?)?--- (a/{f}|/dev/null)\n',
                       re.M).search(text)
    if not start:
        sys.exit(f'tennessine: the patch has no section for {name}')
    end = re.compile(r'^(diff --git |--- (a/|/dev/null))', re.M).search(text, start.end() + 1)
    return start.start(), end.start() if end else len(text)


def refresh(patch, files):
    patch = Path(patch).resolve()
    if files:
        for name in files:
            diff = run('git', 'diff', '--src-prefix=a/', '--dst-prefix=b/', '--', name,
                       capture_output=True, text=True).stdout
            part = diff[diff.index('\n--- ') + 1:] if '\n--- ' in diff else ''
            text = patch.read_text()
            start, end = section_span(text, name)
            patch.write_text(text[:start] + part + text[end:])
            print(f'refreshed {name} in {patch}')
        return 0
    text = patch.read_text()
    names = re.findall(r'^\+\+\+ b/(\S+)', text, re.M)
    with tempfile.TemporaryDirectory() as before:
        for name in names:
            if Path(name).is_file():
                (Path(before) / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(name, Path(before) / name)
        subprocess.run(['patch', '-p1', '-F3', '--no-backup-if-mismatch'], input=text, text=True)
        header = re.split(r'(?m)^(?:---|diff) ', text, maxsplit=1)[0]
        parts = []
        for name in names:
            old = Path(before) / name
            old, label = (old, f'a/{name}') if old.is_file() else ('/dev/null', '/dev/null')
            result = subprocess.run(['diff', '-u', '--label', label, '--label', f'b/{name}',
                                     str(old), name], capture_output=True, text=True)
            # 2: trouble, e.g. no such file outside the tree; writing would empty the patch.
            if result.returncode > 1:
                sys.exit(f'tennessine: {result.stderr.strip()}')
            parts.append(result.stdout)
    patch.write_text(header + ''.join(parts))
    print(f'refreshed {patch}')
    return 0


def upstream():
    def remote(*args):
        return run('git', 'ls-remote', *args, capture_output=True, text=True).stdout
    url = lambda m: run('git', '-C', str(ROOT), 'config', '-f', '.gitmodules', f'submodule.{m}.url',
                        capture_output=True, text=True).stdout.strip()
    key = lambda tag: [int(n) if n.isdigit() else n for n in re.split(r'(\d+)', tag)]
    new = 0
    tags = re.findall(r'refs/tags/(\d+(?:\.\d+)+)', remote('--tags', '--refs', url('helium')))
    want = max(tags, key=key)
    have = subprocess.run(['git', '-C', str(ROOT / 'helium'), 'describe', '--tags', '--exact-match'],
                          capture_output=True, text=True).stdout.strip() or '?'
    if have != want:
        print(f'helium: {have} -> {want}')
        new = 1
    have = run('git', '-C', str(ROOT / 'dubna'), 'rev-parse', 'HEAD', capture_output=True,
               text=True).stdout.strip()
    want = remote(url('dubna'), 'refs/heads/main').split()[0]
    if have != want:
        print(f'dubna: {have[:7]} -> {want[:7]}')
        new = 1
    return new


IMAGE = 'localhost/tennessine-build'


def build_image(build_dir):
    """The build container's image (tools/Containerfile), with Chromium's build dependencies as
    the tree in `build_dir` lists them. Docker's layer cache makes this nearly free when nothing
    changed."""
    context = ROOT / 'work/build-image'
    shutil.rmtree(context, ignore_errors=True)
    context.mkdir(parents=True)
    shutil.copy(ROOT / 'tools/Containerfile', context)
    # COPY needs a file to match when the tree isn't there yet.
    (context / 'install-build-deps.none').write_text('')
    for name in ('install-build-deps.sh', 'install-build-deps.py'):
        script = build_dir / 'tennessine/chromium/src/build' / name
        if script.is_file():
            shutil.copy(script, context)
    run('docker', 'build', '-q', '-t', IMAGE, '-f', str(context / 'Containerfile'),
        '--build-arg', f'UID={os.getuid()}', '--build-arg', f'GID={os.getgid()}', str(context))


# What preparing the tree reads besides src/ and dubna/src/: the Chromium version, Helium's
# pinned downloads (deps.ini), the patches, their translations, the gclient config and hooks,
# domain substitution's lists, and the scripts that run them. Taking in too much costs only a
# needless prepare.
PREP_INPUTS = ('helium/chromium', 'helium/chromium_version.txt', 'helium/deps.ini', 'helium/patches', 'helium/utils',
               'helium/domain_regex.list', 'helium/domain_substitution.list', 'patches',
               'dubna/patches', 'dubna/l10n', 'dubna/tools/translate.py', 'res', 'post-sync.sh',
               '.gclient', 'tennessine.py', 'tools/container-build.sh', 'tools/keep_mtimes.py',
               'tools/name_substitution.py', 'tools/domain_substitution.py',
               'tools/domain_substitution_android.list')
SOURCES = ('dubna/src', 'src')


def files_under(top):
    path = ROOT / top
    files = [path] if path.is_file() else path.rglob('*')
    # A submodule's .git file names its checkout's git folder, which differs by worktree.
    return sorted(f for f in files if f.is_file() and not {'__pycache__', '.git'} & set(f.parts))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def patched_paths():
    """The tree paths that patches/series changes."""
    series = [ROOT / line for line in (ROOT / 'patches/series').read_text().splitlines()
              if line and not line.startswith('#')]
    return {m for p in series for m in re.findall(r'^\+\+\+ b/(\S+)', p.read_text(), re.M)}


def build_inputs():
    """(prep, src): the hash of what preparing the tree reads, and {tree path: (source, hash)}
    of our new files, dubna's then ours, as apply copies them. A new file that a patch also
    changes counts as a prep input: copying it alone would drop the patch's change. So do the
    strings (.grd, .grdp, .xtb): preparing writes their translations and our name into them."""
    prep = hashlib.sha256(chromium_version().encode())
    for top in PREP_INPUTS:
        for path in files_under(top):
            prep.update(str(path.relative_to(ROOT)).encode() + b'\0' + path.read_bytes())
    src = {}
    for top in SOURCES:
        for path in files_under(top):
            src[str(path.relative_to(ROOT / top))] = (str(path.relative_to(ROOT)), digest(path))
    strings = {name for name in src if name.endswith(('.grd', '.grdp', '.xtb'))}
    for name in sorted((patched_paths() | strings) & set(src)):
        prep.update(name.encode() + src[name][1].encode())
    return prep.hexdigest(), src


def version_code():
    """Android's versionCode: 10^9 plus the minutes from 2026-01-01 UTC to the commit's time, so
    each commit's build updates the last one, and stays above Chromium's own codes (805903974
    for 155.0.8059.39 arm64). From the commit, not the clock: a release then has the code of the
    development build of its commit, and builds nothing again for it. Android's ceiling,
    2100000000, is about 2000 years away."""
    time = int(subprocess.run(['git', '-C', str(ROOT), 'log', '-1', '--format=%ct'],
                              capture_output=True, text=True, check=True).stdout)
    return 1000000000 + (time - 1767225600) // 60


# The x64 APK's versionCode: it only goes on emulators, where every build may have the same one,
# and each new code makes R8 and packaging run again. Above every commit's code, so it installs
# over the x64 APKs that had those.
X64_VERSION_CODE = 2000000000


def build(mode, release):
    # One tree for both APKs, moved forward to each new Chromium: out/Default for arm64,
    # out/x64 for the emulator's x86_64.
    build_dir = ROOT / 'work/build'
    (build_dir / 'tennessine').mkdir(parents=True, exist_ok=True)
    build_image(build_dir)
    if not all((KEYS / f).is_file() for f in ('test.jks', 'local.properties')):
        sys.exit(f'tennessine: no APK signing key (test.jks, local.properties) in {KEYS}')
    # No .git: in a git worktree it is a file naming a gitdir outside the container, and with
    # it every git command in the copy fails. H, not exclude, so --delete drops an old one.
    run('rsync', '-a', '--delete', '--filter=H .git', '--exclude=/work', '--exclude=/dubna/rust/oganesson_sync/target',
        '--exclude=/chromium', '--exclude=/keys', '--exclude=/depot_tools', f'{ROOT}/',
        f'{build_dir}/tennessine/')
    # The tree needs preparing again only when a prep input changed or a new file went away. The
    # stamp is in the tree, so any other prepare's git clean removes it; container-build.sh
    # writes it once a prepare is done. A new file changed or added since the stamp is copied in
    # here. Only those: preparing changed some of the others after copying them (our name and
    # the translations in the strings), and copying them again would undo that.
    prep, src = build_inputs()
    tree = build_dir / 'tennessine/chromium/src'
    stamp = tree / '.tennessine-prepared.json'
    last = json.loads(stamp.read_text()) if stamp.is_file() else {}
    hashes = {name: hash for name, (_, hash) in src.items()}
    # A stamp from before it had each file's hash lists only the names: prepare again.
    prepare = (last.get('prep') != prep or not isinstance(last.get('src'), dict)
               or not set(last['src']) <= set(src))
    record = json.dumps({'prep': prep, 'src': hashes})
    if prepare:
        (build_dir / 'prepared.json.new').write_text(record)
    else:
        for name, (path, hash) in src.items():
            if last['src'].get(name) != hash:
                (tree / name).parent.mkdir(parents=True, exist_ok=True)
                copy_if_changed(ROOT / path, tree / name)
        stamp.write_text(record)
    # --name: one build at a time in the shared tree. -u: the tree's files stay the user's.
    os.execvp('docker', ['docker', 'run', '--rm', '-i', '--pids-limit=-1',
                         '--name', 'tennessine-build', '-u', f'{os.getuid()}:{os.getgid()}',
                         '-v', f'{build_dir}:/build', '-v', f'{KEYS}:/keys',
                         '-w', '/build/tennessine', '-e', f'MODE={mode}',
                         '-e', f'PREPARE={"1" if prepare else ""}',
                         '-e', f'RELEASE={"1" if release else ""}',
                         '-e', f'VERSION={chromium_version()}',
                         '-e', f'VERSION_CODE={X64_VERSION_CODE if mode == "x64" else version_code()}',
                         # A job per CPU of the machine: the system limits the containers'
                         # CPUs by the time of day, and a build that starts under the
                         # daytime limit then still fills every CPU at night.
                         '-e', f'JOBS={os.environ.get("JOBS", os.cpu_count())}',
                         # The container's first process ignores SIGTERM unless it traps it:
                         # this one exits on it, which ends the whole build, so stopping the
                         # docker CLI stops the build too.
                         IMAGE, 'sh', '-c',
                         'trap "exit 143" TERM; bash tools/container-build.sh & wait $!'])


# The APK signing key (test.jks, local.properties): every update must be signed with it, or
# Android won't install it over the last one. It exists only there: back the folder up.
KEYS = Path.home() / '.local/share/tennessine-signing'
FDROID = Path.home() / '.local/share/tennessine-fdroid'
FDROID_IMAGE = 'registry.gitlab.com/fdroid/docker-executable-fdroidserver:master'
FDROID_URL = 'https://packages.zakius.xyz/fdroid'
# Runs on the F-Droid host, so the Cloudflare token never leaves it. Arguments: the token's file,
# the zone's name, then the URLs to purge.
PURGE_SCRIPT = '''
import json, sys, urllib.request
token = open(sys.argv[1]).read().strip()
def api(path, body=None):
    request = urllib.request.Request('https://api.cloudflare.com/client/v4/zones' + path,
                                     data=body and json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + token,
                                              'Content-Type': 'application/json'})
    with urllib.request.urlopen(request) as response:
        return json.load(response)['result']
zones = api('?name=' + sys.argv[2])
if not zones:
    sys.exit('the Cloudflare token sees no zone ' + sys.argv[2])
urls = sys.argv[3:]
# Cloudflare takes at most 30 URLs a call.
for i in range(0, len(urls), 30):
    api('/' + zones[0]['id'] + '/purge_cache', {'files': urls[i:i + 30]})
print('purged', len(urls), "files from Cloudflare's cache")
'''


def env(name):
    """NAME from the environment, else from tennessine's .env, which Git ignores: where things
    are deployed stays out of the repository."""
    if name in os.environ:
        return os.environ[name]
    path = ROOT / '.env'
    if not path.exists():
        # A git worktree has no .env of its own: the main checkout's is the one.
        common = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--path-format=absolute',
                                 '--git-common-dir'], capture_output=True, text=True).stdout.strip()
        if common:
            path = Path(common).parent / '.env'
    for line in path.read_text().splitlines() if path.exists() else []:
        key, _, value = line.partition('=')
        if key.strip() == name:
            return value.strip()
    sys.exit(f'tennessine: set {name} in the environment or in {path}, e.g. {name}=myserver:fdroid')



def github_releases():
    """The name fdroid gives each released APK, <package>_<versionCode>.apk, and where it is on
    GitHub, (repository, tag, file), from the release tags on origin (v<version>-<versionCode>,
    as release.yml names them). None when they can't be read."""
    git = lambda *args: subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True)
    slug = re.search(r'github\.com[:/](.+?)(?:\.git)?/?$', git('remote', 'get-url', 'origin').stdout.strip())
    tags = git('ls-remote', '--tags', 'origin', 'v*')
    packages = {a.name.rsplit('_', 1)[0] for a in (FDROID / 'repo').glob('*_*.apk')}
    if not slug or tags.returncode or len(packages) != 1:
        return None
    package = packages.pop()
    return {f'{package}_{code}.apk': (slug[1], f'v{version}-{code}', f'tennessine-{version}-{code}-arm64.apk')
            for version, code in re.findall(r'refs/tags/v(\S+?)-(\d+)(?:\^\{\})?$', tags.stdout, re.M)}


def publish(apk):
    """The repository lives in ~/.local/share/tennessine-fdroid: config.yml, the index signing
    key (keystore.p12, which exists only there: back the folder up), metadata/ and repo/.
    fdroid update, from F-Droid's fdroidserver image, renames the APK to
    <package>_<versionCode>.apk, keeps the newest 3 in repo/ and moves older ones to archive/
    (emptied of its APKs first, so it holds only the ones just moved),
    and signs the index. repo/ and archive/ then go to FDROID_TARGET/www (HOST:DIR, from .env), served by nginx
    (tools/fdroid-compose.yaml) behind the host's Traefik, without the APKs: nginx fetches each
    download from the same file in its GitHub release (tools/fdroid-nginx.conf, with github.map),
    so each APK must be there already, as release.yml makes the release first. That holds for an
    APK no longer in the index too, which a phone with an older one asks for. An APK the repository already has is
    not added again. The repository's own icon is dubna's, as icon.png in that folder:
    fdroid update empties repo/icons and copies it in."""
    out = ROOT / 'work/build/tennessine/chromium/src/out/release'
    apks = [Path(apk)] if apk else sorted(out.glob('*-arm64-v8a.apk'))
    if len(apks) != 1 or not apks[0].is_file():
        sys.exit(f'tennessine: expected one APK, found {[str(a) for a in apks]}')
    if not (FDROID / 'keystore.p12').is_file():
        sys.exit(f'tennessine: no signing key in {FDROID}')
    digest = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    have = {digest(f) for d in ('repo', 'archive') for f in (FDROID / d).glob('*.apk')}
    # The APKs as they are, put back when anything below fails, as a check refusing an APK with no
    # GitHub release: a refused publish leaves the repository as it found it, where an APK left in
    # repo/ would stop the next publish too. The next fdroid update remakes the index.
    kept = Path(tempfile.mkdtemp(prefix='.kept-', dir=FDROID))
    for d in ('repo', 'archive'):
        (kept / d).mkdir()
        for f in (FDROID / d).glob('*.apk'):
            os.link(f, kept / d / f.name)
    try:
        if digest(apks[0]) not in have:
            # The versionCode comes from the commit, so a rebuild of a published commit has its
            # code: it takes the old APK's place, as fdroid wants one APK per code.
            if not apk or apks[0].resolve() == (ROOT / 'work/release-arm64.apk').resolve():
                for same in (FDROID / 'repo').glob(f'*_{version_code()}.apk'):
                    same.unlink()
            shutil.copy2(apks[0], FDROID / 'repo' / apks[0].name)
        # The archive holds only what this update moves out of repo/: older APKs go.
        for old in (FDROID / 'archive').glob('*.apk'):
            old.unlink()
        run('docker', 'run', '--rm', '-u', f'{os.getuid()}:{os.getgid()}', '-e', 'HOME=/tmp',
            # The image checks its own fdroidserver checkout, owned by another user.
            '-e', 'GIT_CONFIG_COUNT=1', '-e', 'GIT_CONFIG_KEY_0=safe.directory',
            '-e', 'GIT_CONFIG_VALUE_0=*', '-v', f'{FDROID}:/repo', '-w', '/repo', FDROID_IMAGE,
            'update', '--rename-apks')
        releases = github_releases()
        if releases is None:
            sys.exit('tennessine: no release tags from origin, which the downloads come from')
        for file in sorted((FDROID / 'repo').glob('*.apk')) + sorted((FDROID / 'archive').glob('*.apk')):
            if file.name not in releases:
                sys.exit(f'tennessine: {file.name} has no GitHub release; release.yml makes it first')
            repository, tag, name = releases[file.name]
            assets = subprocess.run(['gh', 'release', 'view', tag, '-R', repository, '--json', 'assets', '-q',
                                     '.assets[] | "\\(.name) \\(.digest)"'], capture_output=True, text=True).stdout
            if f'{name} sha256:{digest(file)}' not in assets.splitlines():
                sys.exit(f'tennessine: the GitHub release {tag} has no {name} with the SHA-256 of {file.name}')
    except BaseException:
        for d in ('repo', 'archive'):
            for f in (FDROID / d).glob('*.apk'):
                f.unlink()
            for f in (kept / d).iterdir():
                os.replace(f, FDROID / d / f.name)
        print('tennessine: the repository is as it was', file=sys.stderr)
        raise
    finally:
        shutil.rmtree(kept)
    target = env('FDROID_TARGET')
    host, path = target.split(':', 1)
    run('ssh', host, f'mkdir -p {path}/www {path}/nginx')
    # The redirects first, then the index naming the APKs, deleting the APKs the server had.
    # Beside the repository, on disk: the host's /tmp is a tmpfs with a quota that other work fills.
    with tempfile.NamedTemporaryFile('w', suffix='.map', dir=FDROID) as f:
        f.writelines(f'{apk} https://github.com/{repository}/releases/download/{tag}/{name};\n'
                     for apk, (repository, tag, name) in sorted(releases.items()))
        f.flush()
        run('rsync', '--chmod=644', f.name, f'{target}/nginx/github.map')
    run('rsync', '-a', str(ROOT / 'tools/fdroid-nginx.conf'), f'{target}/nginx/default.conf')
    run('rsync', '-a', str(ROOT / 'tools/fdroid-compose.yaml'), f'{target}/compose.yaml')
    run('ssh', host, f'cd {path} && docker compose up -d --quiet-pull && docker compose exec -T fdroid nginx -s reload')
    run('rsync', '-a', '--delete', '--delete-excluded', '--exclude=*.apk',
        f'{FDROID}/repo', f'{FDROID}/archive', f'{target}/www/')
    purge_cloudflare(host)
    return 0


def purge_cloudflare(host):
    """Cloudflare, in front of the server, keeps .jar files for hours whatever nginx says, and
    F-Droid reads entry.jar first: with the old one, phones see no new version. So the files
    fdroid update rewrites under the same name, the top level of repo/ and archive/, leave its
    cache. The API token stays on the host, in the file CLOUDFLARE_TOKEN_FILE (from .env) names
    there, and needs Cache Purge on the zone."""
    zone = '.'.join(FDROID_URL.split('/')[2].split('.')[-2:])
    urls = [f'{FDROID_URL}/{d}/{f.name}' for d in ('repo', 'archive')
            for f in sorted((FDROID / d).iterdir()) if f.is_file() and f.suffix != '.apk']
    run('ssh', host, 'python3', '-', env('CLOUDFLARE_TOKEN_FILE'), zone, *urls, input=PURGE_SCRIPT, text=True)


# Emulators that test --parallel runs at once, each with 4 of the machine's CPUs and 2 GB.
EMULATORS = 6
# How long each job of test --parallel took last, to start the longest first.
TEST_TIMES = ROOT / 'work/test-times.json'
# The device's log after each test that failed, until the same test fails again.
TEST_LOGS = ROOT / 'work/test-failures'


def test_worker(apk, port, jobs, results):
    # Each process imports screenshots with its own device and host forwarding port.
    os.environ['ANDROID_SERIAL'] = f'emulator-{port}'
    os.environ['DEVTOOLS_PORT'] = str(port + 4000)
    sys.exit(run_tests(apk, iter(jobs.get, None), isolated=True, results=results))


def test(apk, parallel=False):
    # A writable local test and the two read-only instances use the same AVD.
    # Take this once for the whole run, across all worktrees.
    cache = Path.home() / '.cache'
    cache.mkdir(exist_ok=True)
    with (cache / 'tennessine-tests.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Waiting up to five minutes for the tennessine AVD', flush=True)
            fd = lock.fileno()
            if subprocess.run(['flock', '-w', '300', str(fd)], pass_fds=(fd,)).returncode:
                sys.exit('Another test session still holds the tennessine AVD')
        return test_suites(apk, parallel)


def test_suites(apk, parallel):
    scripts = sorted((ROOT / 'tools').glob('*_test.py'))
    if not parallel:
        return run_tests(apk, [(script.name,) for script in scripts])
    from multiprocessing import Process, SimpleQueue
    sys.path.insert(0, str(ROOT / 'tools'))
    from screenshots import adb
    from traffic_test import RUNS
    # Each of the traffic test's runs watches the browser for minutes: a job of its own.
    jobs = [(script.name,) for script in scripts if script.name != 'traffic_test.py']
    jobs += [('traffic_test.py', '--run', run) for run in RUNS]
    times = json.loads(TEST_TIMES.read_text()) if TEST_TIMES.exists() else {}
    # A job not timed yet goes first: it may be a long one.
    jobs.sort(key=lambda job: -times.get(' '.join(job), 1000))
    queue, results = SimpleQueue(), SimpleQueue()
    # Then a None for each worker, which ends it.
    for job in [*jobs, *[None] * EMULATORS]:
        queue.put(job)
    # With no adb server running, each worker would start one, and those that lose the port fail.
    adb('start-server')
    workers = [Process(target=test_worker, args=(apk, 5576 + 2 * i, queue, results))
               for i in range(EMULATORS)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    while not results.empty():
        name, seconds = results.get()
        times[name] = seconds
    TEST_TIMES.parent.mkdir(exist_ok=True)
    TEST_TIMES.write_text(json.dumps(times, indent=1, sort_keys=True))
    return int(any(worker.exitcode != 0 for worker in workers))


def exited(emulator):
    """Whether the emulator crashed under a test that failed. Its process is still there for a
    moment after adb loses the device, so poll() can miss the crash."""
    try:
        emulator.wait(timeout=30)
    except subprocess.TimeoutExpired:
        return False
    return True


def run_tests(apk, jobs, isolated=False, results=None):
    """Runs JOBS, each a script of tools/ with its arguments, on one device. With RESULTS, other
    devices run theirs at the same time: each job's output comes whole as it ends, and its name
    and seconds go to RESULTS."""
    sys.path.insert(0, str(ROOT / 'tools'))
    from screenshots import (DATA, PACKAGE, EmulatorExited, adb, device, finish_setup, shell,
                             stop_device)
    out = ROOT / 'work/build/tennessine/chromium/src/out/release'
    apks = [Path(apk)] if apk else sorted(out.glob('*-x86_64.apk'))
    if len(apks) != 1 or not apks[0].is_file():
        sys.exit(f'tennessine: expected one APK, found {[str(a) for a in apks]}; build x64 makes it')
    failed = []
    # Short, disk-backed paths for emulator sockets, overlays and test APKs.
    tmp = tempfile.mkdtemp(prefix='tn-', dir=Path.home() / '.cache')
    tests_env = {**os.environ, 'TMPDIR': tmp}

    def install():
        adb('install', '-r', str(apks[0]))
        # Without it, the browser asks for it in a sheet over the page as it starts, which
        # hides the menu and the views the tests tap (as ublock_test.py grants it). Android
        # has it from 13 (API 33) on.
        if int(shell('getprop ro.build.version.sdk')) >= 33:
            shell(f'pm grant {PACKAGE} android.permission.POST_NOTIFICATIONS')
        # The tests that keep the installed profile start with setup finished.
        adb('root')
        # adbd restarts as root; wait-for-device waits for this device, not any other.
        adb('wait-for-device', timeout=60)
        shell(f'am force-stop {PACKAGE}')
        # A killed emulator can leave Preferences empty after filesystem recovery.
        prefs = f'{DATA}/app_chrome/Default/Preferences'
        shell(f"if [ -e '{prefs}' ] && [ ! -s '{prefs}' ]; then rm -f '{prefs}'; fi")
        finish_setup()
        # An emulator still busy booting can hold the browser up for more than 5 s as it starts.
        # Android then covers it with "isn't responding", and can keep bringing that back after
        # the browser goes on. It doesn't time an app under debugging, which this makes of the
        # next start only: a later hang still shows.
        shell(f'am set-debug-app {PACKAGE}')

    def wait_detached():
        # adb's wait-for-disconnect can return while adb still lists the stopped emulator,
        # and device() takes that row for another session's, or for a running one.
        serial = os.environ['ANDROID_SERIAL'].encode()
        deadline = time.monotonic() + 60
        while b'\n' + serial + b'\t' in adb('devices'):
            if time.monotonic() > deadline:
                sys.exit(f'{serial.decode()} stayed attached after its emulator exited')
            time.sleep(1)

    def start():
        """Starts the emulator, once more if its qemu crashes while Android boots."""
        try:
            return device(isolated=isolated, tmp=tmp)
        except EmulatorExited as error:
            print(f'== start again: {error}', flush=True)
            wait_detached()
            return device(isolated=isolated, tmp=tmp)

    def restart():
        """Starts the crashed emulator again and installs the APK on it."""
        nonlocal emulator
        wait_detached()
        # Set at once, so that the finally below stops it if what follows fails.
        emulator = start()
        if not isolated:
            adb('root')
            adb('wait-for-device', timeout=60)
            # Restore the profile saved by the interrupted script.
            for backup in shell('ls /data/local/tmp/*-profile.tar 2>/dev/null || true').split():
                shell(f'am force-stop {PACKAGE}; find {DATA} -mindepth 1 -delete; '
                      f'tar -C {DATA} -xpf {backup}; chcon -R "$(stat -c %C {DATA})" {DATA}; '
                      f'rm {backup}')
        install()

    emulator = None
    try:
        emulator = start()
        try:
            install()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # The same qemu crash as below can hit the install, which ends the browser's
            # process: the device goes offline at `adb root`.
            if not emulator or not exited(emulator):
                raise
            print('== install again: the emulator crashed', flush=True)
            restart()
        for script, *args in jobs:
            name = ' '.join([script, *args])
            command = [sys.executable, str(ROOT / 'tools' / script), *args]

            def run_job(title):
                if results is None:
                    print(f'== {title}', flush=True)
                    return subprocess.run(command, env=tests_env).returncode
                start = time.monotonic()
                done = subprocess.run(command, env=tests_env, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, errors='replace')
                seconds = round(time.monotonic() - start)
                print(f'== {title} ({seconds} s)\n{done.stdout}', end='', flush=True)
                results.put((name, seconds))
                return done.returncode

            code = run_job(name)
            # Emulator 37.2.13's qemu crashes now and then as Android ends an app's process, in
            # every GPU mode, and on some days several times in a row; 37.3.10 ran the whole suite
            # without it (#66). Read-only AVDs lose the install on restart.
            for _ in range(3):
                if not code or not emulator or not exited(emulator):
                    break
                restart()
                code = run_job(f'{name} again: the emulator crashed')
            if code:
                failed.append(name)
                # The emulator goes away with its log, which says what a test's output can't: a
                # crash, a dialog over the browser, a request that never left.
                log = TEST_LOGS / f'{name.replace(" ", "-")}.logcat'
                log.parent.mkdir(parents=True, exist_ok=True)
                try:
                    log.write_bytes(adb('logcat', '-d', '-b', 'all', timeout=60))
                    print(f'== the log of {name}: {log}', flush=True)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                    print(f'== no log of {name}: {error}', flush=True)
    finally:
        try:
            stop_device(emulator)
            if emulator is not None:
                wait_detached()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f'failed: {", ".join(failed)}' if failed else 'all passed')
    return 1 if failed else 0


def main():
    args = sys.argv[1:]
    command = args.pop(0) if args else ''
    stop = '--stop' in args
    args = [a for a in args if a != '--stop']
    if command == 'apply' and not args:
        return apply(stop)
    if command == 'check':
        beta = None
        if args[:1] == ['--chromium-version']:
            if len(args) < 2 or not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', args[1]):
                sys.exit('Expected a Chromium version after --chromium-version')
            beta = args[1]
            args = args[2:]
        if len(args) <= 1:
            return check(args[0] if args else None, stop, beta)
    if command == 'refresh' and args:
        return refresh(args[0], args[1:])
    if command == 'upstream' and not args:
        return upstream()
    release = '--release' in args
    args = [a for a in args if a != '--release']
    if command == 'build' and args in ([], ['x64']):
        return build(args[0] if args else '', release)
    if command == 'publish' and len(args) <= 1:
        return publish(args[0] if args else None)
    if command == 'test':
        parallel = '--parallel' in args
        if parallel:
            args.remove('--parallel')
        if len(args) <= 1:
            return test(args[0] if args else None, parallel)
    if command == 'version-code' and not args:
        print(version_code())
        return 0
    sys.exit(__doc__)


if __name__ == '__main__':
    sys.exit(main())
