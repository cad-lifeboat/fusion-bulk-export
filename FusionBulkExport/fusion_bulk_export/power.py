"""Keep the computer awake while an export runs.

macOS: a `caffeinate -i -w <pid>` child holds off idle sleep and ends by itself when Fusion
exits (also when it crashes). Windows: SetThreadExecutionState on the exporting thread, cleared
at the end. Guards that overlap on one thread share one assertion. Anywhere else, under the
synthetic test API, or if anything fails, it does nothing but leave a note in the log: staying
awake is a convenience and never stops an export.
"""
import contextlib
import os
import subprocess
import sys
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
_state = threading.local()


def inside_fusion():
    """True only when the real Fusion API is loaded."""
    adsk = sys.modules.get('adsk')
    return adsk is not None and not getattr(adsk, '_synthetic', False)


def _acquire(platform):
    if platform == 'win32':
        import ctypes
        from ctypes import wintypes
        # Own function declarations: other add-ins share ctypes' global loader.
        kernel = ctypes.WinDLL('kernel32')
        call = kernel.SetThreadExecutionState
        call.argtypes = [wintypes.DWORD]
        call.restype = wintypes.DWORD
        if not call(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
            raise OSError('power assertion refused')

        def release():
            if not call(ES_CONTINUOUS):
                raise OSError('power assertion release refused')
        return release
    if platform != 'darwin':
        return None
    child = subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)

    def release():
        child.terminate()
        child.wait(5)
    return release


@contextlib.contextmanager
def keep_awake(platform=None, active=None, log=lambda message: None):
    """Share an assertion across overlapping guards on the exporting thread."""
    platform = sys.platform if platform is None else platform
    if not (inside_fusion() if active is None else active):
        yield
        return

    def note(action, error):
        try:
            log('Note: could not ' + action + ' idle sleep prevention (' + type(error).__name__ + ')'
                + ('; close Fusion when the export ends to release it.'
                   if isinstance(error, subprocess.TimeoutExpired) else ''))
        except Exception:
            pass

    guards = getattr(_state, 'guards', None)
    if guards is None:
        guards = _state.guards = {}
    if platform not in guards:
        release = None
        try:
            release = _acquire(platform)
        except Exception as error:
            note('enable', error)
        guards[platform] = [0, release]
    guard = guards[platform]
    guard[0] += 1
    try:
        yield
    finally:
        guard[0] -= 1
        if guard[0] == 0:
            del guards[platform]
            if guard[1] is not None:
                try:
                    guard[1]()
                except Exception as error:
                    note('release', error)
