#!/usr/bin/env python3
"""Prepare a release of Fusion Bulk Export.

  release.py prepare X.Y.Z

1. Sets "version" in FusionBulkExport/FusionBulkExport.manifest to X.Y.Z.
2. Gathers changes/unreleased/*.md into CHANGELOG.md under "## X.Y.Z".
3. Runs the tests (python -m unittest discover -s tests); on failure the manifest, changelog, and fragments are restored.
4. Builds dist/FusionBulkExport-X.Y.Z.zip and dist/release-notes-X.Y.Z.md, and beside the zip
   dist/FusionBulkExport-X.Y.Z.zip.sha256 (one line, sha256sum format) and
   dist/FusionBulkExport-release.json ({version, zip_url, sha256, protocol}: the same name in
   every release, so other programs can read the newest one from
   releases/latest/download/FusionBulkExport-release.json; see docs/job-protocol.md).
5. Prints the git and GitHub commands that commit, tag, and publish it (all three assets). It
   runs none of them.

  release.py review vX.Y.Z reads the published release and checks its three assets.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import package  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r'^\d+\.\d+\.\d+$')
MANIFEST_VERSION = re.compile(r'("version"\s*:\s*")([^"]*)(")')
UNRELEASED = re.compile(r'^## Unreleased[ \t]*$', re.MULTILINE)
NEXT_HEADING = re.compile(r'^## ', re.MULTILINE)
# Where each release's zip is downloaded from (docs/job-protocol.md, "Installing the add-in").
RELEASES = 'https://github.com/cad-lifeboat/fusion-bulk-export/releases/download'
RELEASE_JSON = 'FusionBulkExport-release.json'
# The job protocol the add-in accepts, read from the add-in's own source (one place to change).
JOBS_SOURCE = Path('FusionBulkExport') / 'fusion_bulk_export' / 'jobs.py'
PROTOCOL_LINE = re.compile(r'^PROTOCOL = (\d+)\s*$', re.MULTILINE)


class ReleaseError(Exception):
    pass


def parse(text):
    return tuple(int(part) for part in text.split('.'))


def bump_manifest(text, new):
    """Manifest text with the version replaced (formatting kept). Returns (text, old version)."""
    match = MANIFEST_VERSION.search(text)
    if not match:
        raise ReleaseError('No "version" in the manifest.')
    old = match.group(2)
    if VERSION.match(old) and parse(new) <= parse(old):
        raise ReleaseError('%s is not newer than the current version %s.' % (new, old))
    return text[:match.start(2)] + new + text[match.end(2):], old


def fragment_note(text):
    """A fragment is exactly one nonempty Markdown bullet line."""
    lines = text.splitlines()
    if len(lines) != 1 or not lines[0].startswith('- ') or not lines[0][2:].strip():
        raise ReleaseError('Each changelog fragment must contain one bullet line starting with "- ".')
    return lines[0]


def move_unreleased(text, new, fragments=()):
    """Combine pending notes under the version, keeping an empty Unreleased section."""
    if re.search(r'^## %s[ \t]*$' % re.escape(new), text, re.MULTILINE):
        raise ReleaseError('CHANGELOG.md already has a %s section.' % new)
    match = UNRELEASED.search(text)
    if not match:
        raise ReleaseError('CHANGELOG.md has no "## Unreleased" section.')
    following = NEXT_HEADING.search(text, match.end())
    notes = text[match.end():following.start() if following else len(text)].strip()
    notes = '\n'.join(filter(None, [notes] + list(fragments)))
    if not notes:
        raise ReleaseError('The "## Unreleased" section of CHANGELOG.md is empty: nothing to release.')
    tail = text[following.start():] if following else ''
    return (text[:match.start()] + '## Unreleased\n\n## ' + new + '\n\n' + notes + '\n'
            + ('\n' + tail if tail else ''), notes)


def run_tests(root):
    """The full suite. Its temporary files go to memory where Linux offers that: the tests wait for
    thousands of small writes, which take minutes on a busy disk (CI runs them on real disks)."""
    memory = Path('/dev/shm')
    place = str(memory) if memory.is_dir() and os.access(str(memory), os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix='fbe-tests-', dir=place) as temp:
        return subprocess.call([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=str(root),
                               env=dict(os.environ, TMPDIR=temp, TEMP=temp, TMP=temp), timeout=1800) == 0


def protocol(root):
    """The job protocol version the add-in in root accepts (jobs.PROTOCOL)."""
    match = PROTOCOL_LINE.search((Path(root) / JOBS_SOURCE).read_text(encoding='utf-8'))
    if not match:
        raise ReleaseError('No "PROTOCOL = <number>" line in %s.' % JOBS_SOURCE.as_posix())
    return int(match.group(1))


def sha256_of(path):
    sha = hashlib.sha256()
    with open(str(path), 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            sha.update(chunk)
    return sha.hexdigest()


def release_assets(new, zip_path, root):
    """Write <zip>.sha256 (sha256sum format) and FusionBulkExport-release.json beside the zip.
    Returns (sha256 path, release.json path)."""
    digest = sha256_of(zip_path)
    sha_path = zip_path.with_name(zip_path.name + '.sha256')
    sha_path.write_bytes(('%s  %s\n' % (digest, zip_path.name)).encode('ascii'))
    info = dict(version=new, zip_url='%s/v%s/%s' % (RELEASES, new, zip_path.name), sha256=digest,
                protocol=protocol(root))
    json_path = zip_path.with_name(RELEASE_JSON)
    json_path.write_bytes((json.dumps(info, indent=2) + '\n').encode('utf-8'))
    return sha_path, json_path


def commands(new, zip_path, notes_path, root, assets=()):
    def relative(path):
        return path.relative_to(root).as_posix() if root in path.parents else str(path)
    files = ' '.join('"%s"' % relative(path) for path in [zip_path] + list(assets))
    return [
        'git add FusionBulkExport/FusionBulkExport.manifest CHANGELOG.md changes/unreleased',
        'git commit -m "%s"' % new,
        'git tag -a v%s -m "%s"' % (new, new),
        'git push origin HEAD v%s' % new,
        'gh release create v%s %s --title "%s" --notes-file "%s"' % (new, files, new, relative(notes_path)),
    ]


def prepare(new, root=ROOT, out_dir=None, tests=run_tests, echo=print):
    """Bump, move the changelog, test, and build. Returns the zip path."""
    if not VERSION.match(new):
        raise ReleaseError('Version must look like 1.2.3, got %r.' % new)
    root = Path(root).resolve()
    out_dir = Path(out_dir) if out_dir else root / 'dist'
    manifest_path = root / package.NAME / (package.NAME + '.manifest')
    changelog_path = root / 'CHANGELOG.md'
    manifest_before = manifest_path.read_text(encoding='utf-8')
    changelog_before = changelog_path.read_text(encoding='utf-8')
    manifest_after, old = bump_manifest(manifest_before, new)
    fragments = {path: path.read_bytes()
                 for path in sorted((root / 'changes' / 'unreleased').glob('*.md'))}
    entries = [fragment_note(data.decode('utf-8')) for data in fragments.values()]
    changelog_after, notes = move_unreleased(changelog_before, new, entries)

    manifest_path.write_text(manifest_after, encoding='utf-8')
    changelog_path.write_text(changelog_after, encoding='utf-8')
    echo('Version %s -> %s; CHANGELOG "Unreleased" is now "%s".' % (old, new, new))
    try:
        echo('Running the tests...')
        if not tests(root):
            raise ReleaseError('Tests failed.')
        zip_path = package.build(out_dir, root)
        assets = release_assets(new, zip_path, root)
        notes_path = out_dir / ('release-notes-%s.md' % new)
        notes_path.write_text(notes + '\n', encoding='utf-8')
        for path in fragments:
            path.unlink()
    except BaseException:
        manifest_path.write_text(manifest_before, encoding='utf-8')
        changelog_path.write_text(changelog_before, encoding='utf-8')
        for path, data in fragments.items():
            path.write_bytes(data)
        echo('Restored the manifest, CHANGELOG.md, and fragments.')
        raise
    echo('Built %s' % zip_path)
    echo('Checksum: %s' % assets[0])
    echo('Release info: %s' % assets[1])
    echo('Release notes: %s' % notes_path)
    echo('')
    echo('Check the diff (git diff), then publish with:')
    for line in commands(new, zip_path, notes_path, root, assets):
        echo('  ' + line)
    return zip_path


def fetch(url):
    """Read a public release resource; never change the repository or the account."""
    request = urllib.request.Request(url, headers={'User-Agent': 'FusionBulkExport-release-check'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def check(tag, download=fetch, echo=print):
    """Check published bytes, independently of the local checkout's version."""
    if not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        raise ReleaseError('Tag must look like v1.2.3.')
    version = tag[1:]
    name = 'FusionBulkExport-%s.zip' % version
    base = '%s/%s/' % (RELEASES, tag)
    failed = []

    def run(label, action):
        try:
            result = action()
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile,
                RuntimeError, NotImplementedError, EOFError, zlib.error) as error:
            echo('FAIL: %s (%s)' % (label, type(error).__name__))
            failed.append(label)
            return None
        echo('OK: ' + label)
        return result

    def listing():
        info = json.loads(download(
            'https://api.github.com/repos/cad-lifeboat/fusion-bulk-export/releases/tags/' + tag))
        if info['tag_name'] != tag or info['draft']:
            raise ValueError('Not a published release')
        return {asset['name'] for asset in info['assets']}

    assets = run('published release', listing)
    data = {}
    for asset in (name, name + '.sha256', RELEASE_JSON):
        def get(asset=asset):
            if assets is None or asset not in assets:
                raise ValueError('Missing asset')
            return download(base + asset)
        data[asset] = run('asset ' + asset, get)

    def checksum():
        if data[name] is None or data[name + '.sha256'] is None:
            raise ValueError('Missing download')
        digest = hashlib.sha256(data[name]).hexdigest()
        expected = '%s  %s' % (digest, name)
        if data[name + '.sha256'].decode('ascii').strip() != expected:
            raise ValueError('Checksum mismatch')
    run('zip checksum', checksum)

    def metadata():
        info = json.loads(data[RELEASE_JSON])
        if (info['version'] != version or info['sha256'] != hashlib.sha256(data[name]).hexdigest()
                or info['zip_url'] != base + name):
            raise ValueError('Release info mismatch')
    run('release JSON version, hash, and URL', metadata)

    def archive_check():
        top = 'FusionBulkExport-%s/' % version
        with zipfile.ZipFile(io.BytesIO(data[name])) as archive:
            for entry in archive.infolist():
                parts = entry.filename.split('/')
                if (not entry.filename.startswith(top) or '..' in parts or
                        '\\' in entry.filename or ':' in entry.filename or
                        (entry.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError('Unsafe archive layout')
            if archive.testzip() is not None:
                raise ValueError('Damaged archive')
            manifest = json.loads(archive.read(top + 'FusionBulkExport/FusionBulkExport.manifest'))
            if manifest['version'] != version:
                raise ValueError('Manifest version mismatch')
    run('zip layout, contents, and manifest version', archive_check)
    return not failed


def main(argv=None):
    parser = argparse.ArgumentParser(description='Prepare a release or check a published release (read-only).')
    sub = parser.add_subparsers(dest='command')
    prep = sub.add_parser('prepare', help='bump the version, move the changelog, test, and build the zip')
    prep.add_argument('version', help='new version, e.g. 0.3.0')
    verify = sub.add_parser('review', help='check a published release without changing it')
    verify.add_argument('tag', help='published tag, e.g. v0.3.0')
    args = parser.parse_args(argv)
    if args.command not in ('prepare', 'review'):
        parser.print_help()
        return 2
    try:
        if args.command == 'review':
            return 0 if check(args.tag) else 1
        prepare(args.version)
    except subprocess.TimeoutExpired:
        print('Tests did not finish within 30 minutes. Run the tests again before releasing.', file=sys.stderr)
        return 1
    except ReleaseError as error:
        print('release: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
