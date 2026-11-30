#!/usr/bin/env python3
"""Check that no private name is in the tracked files or in a commit message.

Usage: privacy_scan.py [REPOSITORY]   (default: the current folder)
       privacy_scan.py --assets FILE...  (release files before upload: zip, .sha256, json, notes)

Lists the tracked text files and the commits (by id) whose message has a banned word, and
exits 1 when there is any; 0 when the repository is clean; 2 when git itself fails or the word
list is missing. It never prints the words.

The words are not in this repository. They come from the PRIVACY_SCAN_WORDS environment variable
(CI: a repository secret) or the file ~/.secrets/privacy-scan-words, as one case-insensitive
regular expression ('word|other word'). Without either the scan refuses to run (status 2), so a
missing list can never pass as a clean scan.
Every commit reachable from HEAD is checked, with one `git log`; the CI job fetches the
whole history for it (actions/checkout with fetch-depth: 0).

With --assets it checks the named files instead (each member of a zip too, by name and by
content), so that nothing generated for a release can carry a banned word either:
scripts/release.py runs it on what it builds, and its printed commands run it again on the
release notes just before `gh release create`.
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

WORDS_ENV = 'PRIVACY_SCAN_WORDS'
WORDS_FILE = Path.home() / '.secrets' / 'privacy-scan-words'


class MissingWords(RuntimeError):
    pass


def load_pattern():
    """The banned-word pattern from PRIVACY_SCAN_WORDS or ~/.secrets/privacy-scan-words.
    Raises MissingWords when neither has one."""
    text = os.environ.get(WORDS_ENV, '').strip()
    if not text and WORDS_FILE.is_file():
        text = WORDS_FILE.read_text(encoding='ascii').strip()
    # The first line is the pattern; lines with a 'name:' prefix are for other tools sharing the list.
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not re.match(r'[a-z-]+: ', line.strip())]
    if not lines:
        raise MissingWords('The privacy scan has no word list: set %s or create %s.' % (WORDS_ENV, WORDS_FILE))
    re.compile(lines[0])
    return lines[0]


class GitError(Exception):
    pass


def git(repository, *args, allowed=(0,)):
    result = subprocess.run(['git', '-C', str(repository)] + list(args), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    if result.returncode not in allowed:
        raise GitError('git %s failed (%d): %s' % (args[0], result.returncode,
                                                   result.stderr.decode('utf-8', 'replace').strip()))
    return result


def bad_files(repository, pattern=None):
    """Tracked text files that contain the pattern (case-insensitive), as git names them."""
    pattern = pattern or load_pattern()
    # git grep: 0 = matches, 1 = none, anything else = an error.
    result = git(repository, '-c', 'core.quotePath=false', 'grep', '-IilE', pattern, allowed=(0, 1))
    return result.stdout.decode('utf-8', 'replace').splitlines()


def bad_commits(repository, pattern=None):
    """Ids of the commits reachable from HEAD whose message contains the pattern."""
    pattern = pattern or load_pattern()
    if git(repository, 'rev-parse', '--verify', '-q', 'HEAD', allowed=(0, 1)).returncode:
        return []  # no commits yet
    log = git(repository, 'log', '--format=%H%x00%B%x00').stdout.decode('utf-8', 'replace')
    fields = log.split('\0')
    words = re.compile(pattern, re.IGNORECASE)
    return [commit.strip() for commit, message in zip(fields[0::2], fields[1::2]) if words.search(message)]


def bad_assets(paths, pattern=None):
    """The files (and 'zip!member' for zip members) whose name or content has the pattern.
    Raises OSError when a file cannot be read, MissingWords without a word list."""
    pattern = pattern or load_pattern()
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
    try:
        load_pattern()
    except (MissingWords, OSError, re.error) as error:
        print('::error::%s' % error)
        return 2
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
