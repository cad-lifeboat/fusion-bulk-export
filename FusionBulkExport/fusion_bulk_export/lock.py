"""export.lock: one export at a time per output folder, also across Fusion processes.

The busy flag in the add-in covers one Fusion; two Fusion processes (or a second job into the
same folder) would otherwise clean each other's staged files mid-export and overwrite each
other's manifest. The lock file holds the process id, the computer's name, and the start time.
It counts as stale (and is taken over) when its process is gone on this computer, or when it
cannot be read and is confirmed old. An export on this computer keeps it however long it runs,
as long as the process is known to be the same one by its creation time. Otherwise (another
computer's lock, or a process that cannot be identified) it is stale once older than STALE_SECONDS, so a crash never
locks the folder forever. Takeover is serialized across processes.
"""
import json
import os
import socket
import sys
import time
import uuid
import subprocess
import tempfile
import hashlib
import threading
from contextlib import contextmanager

from .names import long_path

NAME = 'export.lock'
STALE_SECONDS = 12 * 3600
WRITING_SECONDS = 10  # an unreadable lock this young is being written (see FolderLock.create)
GUARD_SECONDS = 10  # longest wait for another process checking or taking over the same lock
_HELD = set()  # lock files this process holds now


class FolderBusy(Exception):
    """Another export is using this output folder."""


def process_alive(pid):
    """Whether a process with this id runs on this computer. Never signals or stops it."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == 'win32':
        try:
            import ctypes
            # Not ctypes.windll: other add-ins in Fusion share that one and its argument types.
            kernel32 = ctypes.WinDLL('kernel32')
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return kernel32.GetLastError() != 87  # only invalid pid proves absence
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True  # cannot tell: the age limit still applies
    try:
        os.kill(pid, 0)  # signal 0: only asks whether the process exists
    except ProcessLookupError:
        return False
    except OSError:
        return True  # no permission, or unknown: not proof that the owner is gone
    return True


def process_identity(pid):
    """Process creation time, when the operating system permits reading it."""
    try:
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL('kernel32')  # our own, as in process_alive
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                times = [wintypes.FILETIME() for _ in range(4)]
                if kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
            finally:
                kernel.CloseHandle(handle)
        else:
            # UTC and the C locale: a time-zone or daylight-saving change must not make a live
            # process look like a new one.
            env = dict(os.environ, TZ='UTC', LC_ALL='C')
            return subprocess.check_output(['ps', '-o', 'lstart=', '-p', str(pid)],
                                           stderr=subprocess.DEVNULL, env=env, timeout=1).decode().strip() or None
    except Exception:
        pass
    return None


_MUTEX = threading.Lock()
_GUARD_ROOT = tempfile.gettempdir()


@contextmanager
def takeover_guard(path):
    # Keep the inode: unlinking a guard lets waiters lock different files.
    key = hashlib.sha256(os.path.abspath(path).encode()).hexdigest()
    guard = os.path.join(_GUARD_ROOT, 'fusion-export-' + key + '.guard')
    if not _MUTEX.acquire(timeout=GUARD_SECONDS):
        raise FolderBusy('Export lock is busy. Wait for the other export to finish, then run again.')
    try:
        with open(guard, 'a+b') as stream:
            with _file_guard(stream):
                yield
    finally:
        _MUTEX.release()


@contextmanager
def _file_guard(stream):
    # The guard is held only while a lock is checked or taken over: wait for it, but not forever.
    deadline = time.monotonic() + GUARD_SECONDS
    while True:
        try:
            # Lock byte 0 without writing it: on Windows another handle's lock makes that write fail.
            stream.seek(0)
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except (BlockingIOError, PermissionError):  # another process holds it
            if time.monotonic() >= deadline:
                raise FolderBusy('Export lock is busy. Wait for the other export to finish, then run again.') from None
            time.sleep(0.05)
    try:
        yield
    finally:
        stream.seek(0)
        if sys.platform == 'win32':
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)



class FolderLock:
    def __init__(self, root, clock=time.time):
        self.path = os.path.join(str(root), NAME)
        self.clock = clock
        self.held = False

    def facts(self):
        try:
            with open(long_path(self.path), encoding='utf-8') as stream:
                value = json.loads(stream.read())
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def stale(self):
        facts = self.facts()
        if facts is None:
            # Unreadable or empty: stale, unless it was made a moment ago (an export creating it
            # where a lock cannot be written in one step; see acquire()).
            try:
                age = time.time() - os.stat(long_path(self.path)).st_mtime
            except FileNotFoundError:
                return True
            except OSError:
                return False  # cannot inspect it: do not take an owner's lock
            return not (-WRITING_SECONDS < age < WRITING_SECONDS)
        started = facts.get('started')
        expired = not isinstance(started, (int, float)) or self.clock() - started > STALE_SECONDS
        if facts.get('host') != socket.gethostname():
            return expired  # another computer's export (a shared folder): only the age tells
        if facts.get('pid') == os.getpid():
            return self.path not in _HELD  # this process holds no such lock: left from before
        identity = process_identity(facts.get('pid'))
        if not process_alive(facts.get('pid')):
            return True
        if facts.get('identity') and identity:
            return facts['identity'] != identity  # the same process, even after days or while paused
        return expired  # some process has that id, perhaps not the export

    def acquire(self):
        with takeover_guard(self.path):
            self._acquire()

    def _acquire(self):
        """Take the lock, or raise FolderBusy."""
        data = json.dumps(dict(pid=os.getpid(), host=socket.gethostname(), started=self.clock(),
                               identity=process_identity(os.getpid()))).encode('utf-8')
        for _ in range(2):
            try:
                self.create(data)
            except FileExistsError:
                if not self.stale():
                    raise FolderBusy('Another export is using this folder.')
                try:
                    os.unlink(long_path(self.path))
                except FileNotFoundError:
                    pass
                continue
            self.held = True
            _HELD.add(self.path)
            return
        raise FolderBusy('Another export is using this folder.')

    def create(self, data):
        """Create the lock with its contents in one step: written to a temporary file, then
        hard-linked to the lock's name, which fails (FileExistsError) when the lock exists, so
        no one ever sees it empty. Where hard links are not available (some network or FAT
        drives), an exclusive create then a write; stale() gives such a lock a moment."""
        temporary = '%s.%s.tmp' % (self.path, uuid.uuid4().hex[:12])
        try:
            with open(long_path(temporary), 'wb') as stream:
                stream.write(data)
            try:
                os.link(long_path(temporary), long_path(self.path))
                return
            except FileExistsError:
                raise
            except (OSError, NotImplementedError, AttributeError):
                pass  # no hard links here: the exclusive create below
        finally:
            try:
                os.unlink(long_path(temporary))
            except OSError:
                pass
        handle = os.open(long_path(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)

    def release(self):
        if not self.held:
            return
        self.held = False
        _HELD.discard(self.path)
        try:
            os.unlink(long_path(self.path))
        except OSError:
            pass
