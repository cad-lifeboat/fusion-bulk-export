"""Short paths for Fusion to write to.

Fusion's exporter hangs (its main thread stops, with no dialog) when handed a path over 260
characters on Windows, even with the "\\\\?\\" prefix. So Fusion is never given an item's final
path: it writes to a short file in a staging folder, and this add-in then moves the file to its
readable final path, which may be as long as the file system allows (names.long_path).

The staging folder is ".staging" at the output root, or a folder in the system's temporary folder
when the output folder is itself so deep that even that would be long, or is a Windows network
path (\\\\server\\share\\...: Fusion is only ever handed local short paths; a mapped drive letter
such as X: is used like any drive). From the temporary folder a file is copied to the output
folder under a temporary name and then renamed, so a final file is never half-written. The
staging folder is emptied when a run starts and when it ends.
"""
import errno
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import uuid

from .names import is_unc, long_path

NAME = '.staging'
MAX_FOLDER = 200    # characters in the staging folder's path; a staged file adds about 20
FUSION_LIMIT = 259  # Fusion is never given a longer path (nor a "\\?\" one)


def replace_file(source, target):
    """Allow a sync client a bounded moment to release a file handle."""
    for attempt in range(6):
        try:
            os.replace(long_path(source), long_path(target))
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


class Staging:
    def __init__(self, root, temporary=None, windows=None):
        windows = sys.platform == 'win32' if windows is None else windows
        root = Path(root)
        folder = root / NAME
        if len(str(folder)) > MAX_FOLDER or (windows and is_unc(root)):
            base = Path(temporary or tempfile.gettempdir())
            folder = base / ('FusionBulkExport-' + hashlib.sha256(str(root).encode('utf-8')).hexdigest()[:10])
        self.folder = folder

    def path(self, suffix=''):
        """A new short file path in the staging folder (the folder is created; the file is not)."""
        os.makedirs(long_path(self.folder), exist_ok=True)
        path = str(self.folder / (uuid.uuid4().hex[:12] + suffix))
        if len(path) > FUSION_LIMIT:
            raise ValueError('No short staging path is available (%d characters)' % len(path))
        return path

    def fresh_folder(self):
        """A new empty folder in the staging folder."""
        path = self.path()
        os.makedirs(long_path(path))
        return path

    def ready(self, staged):
        """Return readable nonempty output immediately, retrying briefly if unavailable.

        Only accept an alternate spelling tied to this unique request, never an unrelated
        staging file. The normal path does not scan the folder or wait.
        """
        requested = Path(staged)
        for attempt in range(20):
            try:
                path = requested
                if not os.path.isfile(long_path(path)):
                    candidates = [p for p in requested.parent.iterdir()
                                  if p.name.lower().startswith(requested.stem.lower())
                                  and p.suffix.lower() == requested.suffix.lower()]
                    if len(candidates) == 1:
                        path = candidates[0]
                with open(long_path(path), 'rb') as stream:
                    if stream.read(1):
                        return str(path)
            except OSError as error:
                if error.errno not in (errno.ENOENT, errno.EACCES, errno.EPERM):
                    raise
            if attempt < 19:
                time.sleep(0.05)
        raise OSError(errno.EIO, 'Fusion output is missing, empty, or locked')

    def place(self, staged, final):
        """Move output into place, replacing the destination selected by resume."""
        staged = self.ready(staged)
        try:
            replace_file(staged, final)
        except OSError as error:
            if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
                raise
            # A short unique name beside the destination also avoids extending an already
            # maximum-length filename with '.partial'. Never reuse another run's partial.
            partial = str(Path(final).parent / (uuid.uuid4().hex + '.partial'))
            try:
                shutil.copyfile(long_path(staged), long_path(partial))
                with open(long_path(partial), 'r+b') as stream:  # Windows: fsync needs write access
                    os.fsync(stream.fileno())
                replace_file(partial, final)
            finally:
                try:
                    os.unlink(long_path(partial))
                except OSError:
                    pass
            try:
                os.unlink(long_path(staged))
            except OSError:
                pass  # publication succeeded; a locked staging leftover is cleaned next run
        return str(final)

    def clean(self):
        """Remove whatever a run left in the staging folder. Never raises."""
        shutil.rmtree(long_path(self.folder), ignore_errors=True)
