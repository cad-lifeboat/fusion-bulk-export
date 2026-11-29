#!/usr/bin/env python3
"""Check that no private name is in the tracked files or in a commit message.

Usage: privacy_scan.py [REPOSITORY]   (default: the current folder)
       privacy_scan.py --assets FILE...  (release files before upload: zip, .sha256, json, notes)

Lists the tracked text files and the commits (by id) whose message has a banned word, and
exits 1 when there is any; 0 when the repository is clean; 2 when git itself fails. It never
prints the words: they are stored encoded so that this file does not contain them itself.
Every commit reachable from HEAD is checked, with one `git log`; the CI job fetches the
whole history for it (actions/checkout with fetch-depth: 0).

With --assets it checks the named files instead (each member of a zip too, by name and by
content), so that nothing generated for a release can carry a banned word either:
scripts/release.py runs it on what it builds, and its printed commands run it again on the
release notes just before `gh release create`.
"""
import base64
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ENCODED = ('ZHV0Y2h8c29saWRjcmFmdHxjYWRtcGVnfGNhZCA/bGVhcHxjbGF1ZGV8Y29kZXh8YW50aHJvcGljfG9wZW5haXxyYXlr'
           'aG9sb3xzcGFuaWVyfGNvaGVzaW9ufHJvdGFyeXxhZG9tfG5lbWExN3xtaW5pMjU2fHRhaWwyNjYz')
PATTERN = base64.b64decode(ENCODED).decode('ascii')


class GitError(Exception):
    pass


def git(repository, *args, allowed=(0,)):
    result = subprocess.run(['git', '-C', str(repository)] + list(args), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    if result.returncode not in allowed:
        raise GitError('git %s failed (%d): %s' % (args[0], result.returncode,
                                                   result.stderr.decode('utf-8', 'replace').strip()))
    return result


def bad_files(repository, pattern=PATTERN):
    """Tracked text files that contain the pattern (case-insensitive), as git names them."""
    # git grep: 0 = matches, 1 = none, anything else = an error.
    result = git(repository, '-c', 'core.quotePath=false', 'grep', '-IilE', pattern, allowed=(0, 1))
    return result.stdout.decode('utf-8', 'replace').splitlines()


def bad_commits(repository, pattern=PATTERN):
    """Ids of the commits reachable from HEAD whose message contains the pattern."""
    if git(repository, 'rev-parse', '--verify', '-q', 'HEAD', allowed=(0, 1)).returncode:
        return []  # no commits yet
    log = git(repository, 'log', '--format=%H%x00%B%x00').stdout.decode('utf-8', 'replace')
    fields = log.split('\0')
    words = re.compile(pattern, re.IGNORECASE)
    return [commit.strip() for commit, message in zip(fields[0::2], fields[1::2]) if words.search(message)]


def bad_assets(paths, pattern=PATTERN):
    """The files (and 'zip!member' for zip members) whose name or content has the pattern.
    Raises OSError when a file cannot be read."""
    words = re.compile(pattern.encode('ascii'), re.IGNORECASE)
    found = []
    for path in paths:
        path = Path(path)
        data = path.read_bytes()
        if words.search(path.name.encode('utf-8')) or words.search(data):
            found.append(str(path))
        if zipfile.is_zipfile(str(path)):
            try:
                with zipfile.ZipFile(str(path)) as archive:
                    for member in archive.namelist():
                        if words.search(member.encode('utf-8')) or words.search(archive.read(member)):
                            found.append('%s!%s' % (path, member))
            except zipfile.BadZipFile as error:
                raise OSError('%s is not a readable zip: %s' % (path, error))
    return found


def main_assets(paths):
    if not paths:
        print('::error::--assets needs at least one file.')
        return 2
    try:
        found = bad_assets(paths)
    except OSError as error:
        print('::error::The privacy scan could not run: %s' % error)
        return 2
    for name in found:
        print(name)
    if found:
        print('::error::A banned word is in the release %s listed above. Do not upload %s.'
              % (('file', 'it') if len(found) == 1 else ('files', 'them')))
        return 1
    print('Privacy scan: no banned word in the %s.'
          % ('release file' if len(paths) == 1 else '%d release files' % len(paths)))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['--assets']:
        return main_assets(argv[1:])
    repository = argv[0] if argv else '.'
    try:
        files, commits = bad_files(repository), bad_commits(repository)
    except (GitError, OSError) as error:
        print('::error::The privacy scan could not run: %s' % error)
        return 2
    for name in files:
        print(name)
    if files:
        print('::error::The %s listed above %s a banned word. Remove it before merging.'
              % ('file' if len(files) == 1 else '%d files' % len(files), 'contains' if len(files) == 1 else 'contain'))
    for commit in commits:
        print(commit)
    if commits:
        print('::error::The %s listed above %s a banned word in %s message.'
              % ('commit' if len(commits) == 1 else '%d commits' % len(commits),
                 'has' if len(commits) == 1 else 'have', 'its' if len(commits) == 1 else 'their'))
    if not files and not commits:
        print('Privacy scan: no banned word in the tracked files or the commit messages.')
    return 1 if files or commits else 0


if __name__ == '__main__':
    sys.exit(main())
