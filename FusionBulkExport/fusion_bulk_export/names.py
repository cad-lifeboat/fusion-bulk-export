"""File and folder names on disk: the real names from Fusion, made safe for Windows and macOS.

- clean(): keeps Unicode (NFC), replaces only characters Windows or macOS cannot store,
  trims trailing dots and spaces, guards reserved Windows names and caps a name at 100
  characters.
- Names: decides the name of each folder and file inside one output directory. Folders and files share one namespace of full names; a short suffix ("~1a2b",
  from the item's identity) is added only when two different items would get the same name,
  compared without regard to case. The choices are rebuilt from the manifest
  on every run, so an item keeps its name from run to run.
- long_path(): Windows' 260-character limit is avoided with the "\\\\?\\" prefix for this
  add-in's own file access. Fusion itself is never handed a long or prefixed path (it hangs on
  one): fusion_path() refuses them, and Fusion writes to short staging paths (staging.py).
"""
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

NAME_LIMIT = 100        # characters in one cleaned name (a design's stem before " v3.f3d")
WINDOWS_NAME_LIMIT = 64  # on Windows: typical layouts then stay under its 260-character paths
NAME_BYTES = 200        # and UTF-8 bytes, since macOS allows 255 bytes per name
ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {'COM%d' % i for i in range(1, 10)} | {'LPT%d' % i for i in range(1, 10)}
RESERVED |= {prefix + digit for prefix in ('COM', 'LPT') for digit in '¹²³'}
# Where a design's older versions are moved once its newest is saved (core.OLDER_MOVE, the default):
# a folder at the top of the output folder, holding them under their own relative paths.
OLDER_FOLDER = 'Older versions'
# Where the CAM tool libraries go (toollibs.py): a folder at the top of the output folder, one .json
# file per library under "<location>/<folders>/". Never a hub's folder name, like OLDER_FOLDER.
TOOL_FOLDER = 'Tool libraries'
# Drawings and electronics the person saves by hand (hand.py), and the page that lists them.
HAND_FOLDER = 'Saved by hand'
HAND_PAGE = 'Drawings to save by hand.html'
# Files the add-in and its command line keep in the output folder: never a hub's folder name.
ROOT_FILES = ('manifest.json', 'manifest.json.tmp', 'manifest.journal', 'export.log', 'autorun.log',
              'autorun-result.json', 'inventory.json', 'diagnostics.json', 'STOP', '.write-check',
              'index.html', 'index.csv', '.staging', 'export.lock', 'progress.json', 'fusion-busy.json',
              'export-resume.json', 'export-resume.json.tmp',
              'manifest.json.recovery', 'manifest.json.recovery.tmp',
              OLDER_FOLDER, TOOL_FOLDER, HAND_FOLDER, HAND_PAGE)

WINDOWS_LIMIT = 259     # characters in a full path without the long-path prefix (and Fusion's limit)
# On Windows the output folder itself may be at most this long: below it the files keep their
# names (paths past 260 characters are written with the long-path prefix and reported), but a
# longer root leaves too little room for even the shortened layout, and Windows' own tools stop
# being able to open the folder.
OUTPUT_ROOT_LIMIT = 200
# Explorer and most Windows programs cannot open, copy, or unzip a file whose full path is over
# WINDOWS_LIMIT. A new file's path is therefore kept shorter (compact): in the output folder with
# room to be moved into "Older versions" later ("Older versions/", " (2)"), and in itself short
# enough to be copied or unzipped into another folder with a path of up to 58 characters.
WINDOWS_MOVE_ROOM = len(OLDER_FOLDER + '/') + len(' (2)')
WINDOWS_RELATIVE_LIMIT = 200
TAG_ROOM = len('~1a2b')
WINDOWS_LONG_LIMIT = 32000
MAC_LIMIT = 1023        # bytes in a full path on macOS
OTHER_LIMIT = 4095


def output_root_problem(path, platform=None):
    """Why this output folder cannot be used (one plain sentence and what to do), or None. Only
    Windows limits it: OUTPUT_ROOT_LIMIT characters."""
    platform = sys.platform if platform is None else platform
    if platform != 'win32':
        return None
    length = windows_length(path or '')
    if length <= OUTPUT_ROOT_LIMIT:
        return None
    return ('The output folder\'s path is %d characters long; on Windows it can be at most %d. '
            'Choose a shorter folder, such as C:\\FusionExport.' % (length, OUTPUT_ROOT_LIMIT))


def clean(value, limit=NAME_LIMIT):
    """One readable name for a file or folder for a Fusion name."""
    value = unicodedata.normalize('NFC', str(value))
    value = ILLEGAL.sub('_', value).strip().rstrip(' .')
    if value.split('.')[0].rstrip(' ').upper() in RESERVED:
        value = '_' + value
    if value.startswith('.'):
        value = '_' + value.lstrip('.')
    value = shorten(value, limit)
    # A small stem budget (for example, beside a long upload extension) can
    # turn a safe name into a device name. Keep all already safe paths stable.
    if value.split('.')[0].rstrip(' ').upper() in RESERVED:
        value = shorten('_' + value, limit)
    return value or '_'


def shorten(value, limit=NAME_LIMIT):
    if len(value) > limit:
        value = value[:limit]
    while len(value.encode('utf-8')) > NAME_BYTES:
        value = value[:-1]
    return value.rstrip(' .')


def tag(identity, length=4):
    return hashlib.sha256(str(identity).encode('utf-8')).hexdigest()[:length]


def fold(name):
    """Comparison key: Windows and macOS (by default) ignore case."""
    return unicodedata.normalize('NFC', name).casefold()


# The second archive of an assembly with linked components, written only while the testing switch
# core.LINKED_COPIES_ENV is on: "<stem> v<version> (with linked parts, experimental).f3d", a copy
# whose links were removed in memory so the linked parts' geometry is inside. Not offered to users:
# such copies crashed Fusion when opened in tests on real Fusion. The suffix comes after the
# design's cleaned (and, on Windows, capped) name, so it is never cut.
LINKED_PARTS = ' (with linked parts, experimental)'
LINKED_SUFFIX = LINKED_PARTS + '.f3d'
# A design's files: "<stem> v<version>" plus these. All are claimed together, so an uploaded
# "Bracket v3.step" or "Bracket v3.png" and a design's export can never share a path. ".f3z" is the
# file built beside an assembly when asked for (f3z.py).
DESIGN_SUFFIXES = ('.f3d', '.step', '.png', '.igs', '.sat', '.smt', '.stl', '.3mf', '.obj', '.mtl', '.usdz', LINKED_SUFFIX, '.f3z')


def design_suffixes(version):
    return [' v%d%s' % (int(version), suffix) for suffix in DESIGN_SUFFIXES]


def entry_names(entry):
    """The full file names a manifest entry (schema 2) uses in its folder: those of its recorded
    files and thumbnail, and those its base name stands for (also for a failed entry)."""
    location = entry.get('location')
    names = []
    older = [dict(path=record.get('kept_as')) for record in entry.get('f3z_older') or [] if isinstance(record, dict)]
    bundle = entry.get('f3z') if isinstance(entry.get('f3z'), dict) else {}
    for info in list(entry.get('files') or []) + [entry.get('thumbnail') or {}, bundle] + older:
        folder, _, name = str(info.get('path') or '').rpartition('/')
        if name and folder == location:
            names.append(name)
    base = entry.get('base')
    if base is not None:
        if entry.get('kind') == 'file':
            extension = entry.get('extension')
            names.append(base + ('.' + extension if extension else ''))
        elif entry.get('version') is not None:
            names += [base + suffix for suffix in design_suffixes(entry['version'])]
    return names


class Names:
    """The names taken in each output directory: one namespace per directory for everything in
    it (folders, design archives, STEP files, thumbnails, other files), by full name compared
    without regard to case, as Windows and macOS do."""
    def __init__(self):
        self.taken = {}  # directory -> {folded full name: identity}
        self.bases = {}  # (directory, identity) -> last recorded or allocated base
        for name in ROOT_FILES:
            self.taken.setdefault('', {})[fold(name)] = 'reserved'

    def claim(self, directory, name, identity):
        """A folder's name in directory: name itself, or name~tag if another item has it."""
        return self.claim_group(directory, name, [''], identity)

    def claim_group(self, directory, base, suffixes, identity, free=None):
        """The base name for identity such that every base + suffix in directory is taken by no
        other item (and free(full name) is true, when given: the disk check). base itself, else
        base~tag with a tag from the identity. All the names are then taken for identity."""
        taken = self.taken.setdefault(directory, {})
        # Room for the longest suffix when a name is shortened for its tag. The linked-parts copy's
        # suffix is left out of it: counting it would change the tagged names of designs exported
        # before it existed (names stay within the per-name limits with it all the same).
        longest = max([len(suffix) for suffix in suffixes if not suffix.endswith(LINKED_SUFFIX)] or [0])
        candidates = [base if not length else (
            shorten(base, max(NAME_LIMIT - longest - length - 1, 1)) + '~' + tag(identity, length))
            for length in (0, 4, 8, 64)]
        # A long collision tag plus a multibyte base can exceed a component's byte
        # limit, especially for the linked-parts archive. Trim only when needed so
        # existing names that already fit keep their spelling.
        byte_room = 255 - max([len(suffix.encode('utf-8')) for suffix in suffixes] or [0])
        for index, candidate in enumerate(candidates):
            stem, marker, digest = candidate.rpartition('~') if index else (candidate, '', '')
            while len((stem + marker + digest).encode('utf-8')) > byte_room and stem:
                stem = stem[:-1]
            candidates[index] = stem.rstrip(' .') + marker + digest
        preferred = self.bases.get((directory, identity))
        candidates.sort(key=lambda candidate: candidate != preferred)
        for candidate in candidates:
            full = [candidate + suffix for suffix in suffixes]
            if all(taken.get(fold(name)) in (None, identity) for name in full) and \
                    (free is None or all(free(name) for name in full)):
                for name in full:
                    taken[fold(name)] = identity
                self.bases[directory, identity] = candidate
                return candidate
        raise ValueError('No free name for ' + json.dumps(base, ensure_ascii=False))

    def directory(self, segments):
        """segments: [(cleaned name, identity), ...] from the output root down. Returns the
        relative directory as a list of names."""
        directory = []
        for name, identity in segments:
            directory.append(self.claim('/'.join(directory), name, identity))
        return directory

    def remember(self, entry):
        """Take the names a manifest entry (schema 2) already uses."""
        location, identities = entry.get('location'), entry.get('identities')
        if entry.get('shortened') or location is None or not identities or entry.get('base') is None:
            return
        parts = [part for part in location.split('/') if part]
        if len(parts) != len(identities):
            return
        for index, (name, identity) in enumerate(zip(parts, identities)):
            self.taken.setdefault('/'.join(parts[:index]), {}).setdefault(fold(name), identity)
            self.bases['/'.join(parts[:index]), identity] = name
        taken = self.taken.setdefault('/'.join(parts), {})
        self.bases['/'.join(parts), 'file:' + str(entry['id'])] = entry['base']
        for name in entry_names(entry):
            taken.setdefault(fold(name), 'file:' + str(entry['id']))

    def pass_on(self, entry, before):
        """The names of entry, taken under its earlier cloud id before, are its present id's."""
        location, old, new = entry.get('location'), 'file:' + str(before), 'file:' + str(entry['id'])
        taken = self.taken.get(location, {})
        for name in entry_names(entry):
            if taken.get(fold(name)) == old:
                taken[fold(name)] = new
        if (location, old) in self.bases:
            self.bases[location, new] = self.bases[location, old]


def compact(segments, base, ending, root, heads, limit=WINDOWS_NAME_LIMIT):
    """(segments, base) for a file on Windows: as given while its path is short enough, else with
    fewer and shorter folder names. segments: [(cleaned name, identity), ...] from root down;
    ending: characters kept free after base; heads: how many leading folders always stay (hub,
    project).

    The folders after them become one, "<last folder's name>~1a2b", with a tag from that folder's
    identity: the files of one folder that need it stay together, and two folders of one name stay
    apart. Then the names themselves are cut. The manifest and the report keep the full names. As
    given when nothing is short enough (a very long output folder); such files are reported."""
    room = WINDOWS_LIMIT - windows_length(root) - 1
    ending += TAG_ROOM

    def length(parts, name):
        return windows_length('/'.join([part for part, _ in parts] + [name])) + ending

    def cut(name, identity, size):
        short = clean(name, size)
        return short, identity if short == name else 'short:' + identity

    wanted = min(room - WINDOWS_MOVE_ROOM, WINDOWS_RELATIVE_LIMIT)
    if length(segments, base) <= wanted:
        return segments, base
    parts, name = segments, base
    for head, tail, stem in ((limit, 40, limit), (24, 24, 40), (12, 12, 24), (12, 8, 12)):
        parts = [cut(part, identity, head) for part, identity in segments[:heads]]
        if len(segments) > heads:
            last, identity = segments[-1]
            parts.append((clean(last, tail) + '~' + tag(identity), 'short:' + identity))
        name = clean(base, stem)
        if length(parts, name) <= wanted:
            return parts, name
    return (parts, name) if length(parts, name) <= room else (segments, base)


def older_path(root, relative, platform=None):
    """Where in the Older versions folder a file with this relative path goes: under the same path,
    or on Windows, when that is too long for Explorer (a file saved by an earlier version of this
    add-in), in one folder for all its folders, as compact does. The file's own name is kept."""
    root, whole = Path(root), OLDER_FOLDER + '/' + relative
    if (sys.platform if platform is None else platform) != 'win32':
        return root / whole
    parts = relative.split('/')
    room = WINDOWS_LIMIT - len(' (2)')
    if len(parts) > 3 and windows_length(root / whole) > room:
        folder = clean(parts[-2], 40) + '~' + tag('/'.join(parts[:-1]))
        for size in (WINDOWS_NAME_LIMIT, 12):
            short = '/'.join([OLDER_FOLDER] + [clean(part, size) for part in parts[:2]] + [folder, parts[-1]])
            if windows_length(root / short) <= room:
                return root / short
    return root / whole


def absolute_path(path, pathmodule=None):
    """path made absolute without following links or drives: a mapped network drive keeps its
    letter (X:\\Exports, never the \\\\server\\share it maps to, as Path.resolve() gives on
    Windows), a symbolic link keeps its own path, "." and ".." are folded. pathmodule: os.path
    (default), or ntpath / posixpath in tests."""
    import os
    pathmodule = pathmodule or os.path
    return pathmodule.normpath(pathmodule.abspath(pathmodule.expanduser(str(path))))


def is_unc(path):
    """Whether path is a Windows network path (\\\\server\\share\\...), not a drive letter."""
    text = str(path).replace('/', '\\')
    return text.lower().startswith('\\\\?\\unc\\') or text.startswith('\\\\') and not text.startswith('\\\\?\\') and not text.startswith('\\\\.\\')


def windows_length(path):
    return len(str(path).encode('utf-16-le')) // 2


def long_path(path, windows=None):
    """path as a string for file-system calls; on Windows with the \\\\?\\ prefix so that
    paths longer than 260 characters work. Relative or already prefixed paths are unchanged."""
    windows = sys.platform == 'win32' if windows is None else windows
    text = str(path)
    if not windows:
        return text
    text = text.replace('/', '\\')
    import ntpath
    if not text.startswith('\\\\?\\'):
        text = ntpath.normpath(text)
    if text.startswith('\\\\?\\') or not (text.startswith('\\\\') or re.match(r'^[A-Za-z]:\\', text)):
        return text
    if text.startswith('\\\\'):
        return '\\\\?\\UNC\\' + text[2:]
    return '\\\\?\\' + text


def fusion_path(path, windows=None):
    """The path string handed to Fusion. Fusion hangs when given a path over 260 characters on
    Windows (even with the \\\\?\\ prefix), so a long or prefixed path is refused here; Fusion
    writes to a short staging path instead (staging.py)."""
    text = str(path)
    if text.startswith('\\\\?\\') or windows_length(text) > WINDOWS_LIMIT:
        raise ValueError('Path too long to hand to Fusion (%d characters)' % windows_length(text))
    return text


def too_long(path, platform=None):
    """Whether Fusion and the file system can be expected to fail on this full path."""
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return windows_length(path) > WINDOWS_LONG_LIMIT
    return len(str(path).encode('utf-8')) > (MAC_LIMIT if platform == 'darwin' else OTHER_LIMIT)
