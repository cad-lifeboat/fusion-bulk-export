"""Power assertions are optional and last until the last export guard exits."""
import ctypes
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fusion_bulk_export import power


class PowerTests(unittest.TestCase):
    def test_nested_windows_releases_only_after_outer_exit(self):
        def native_call(flags):
            from ctypes import wintypes
            self.assertEqual(call.argtypes, [wintypes.DWORD])
            self.assertIs(call.restype, wintypes.DWORD)
            return flags
        call = Mock(side_effect=native_call)
        with patch.object(ctypes, 'WinDLL', return_value=SimpleNamespace(
                SetThreadExecutionState=call), create=True) as loader:
            with power.keep_awake(platform='win32', active=True):
                with power.keep_awake(platform='win32', active=True):
                    pass
                self.assertNotIn(unittest.mock.call(power.ES_CONTINUOUS), call.call_args_list)
            loader.assert_called_once_with('kernel32')
            from ctypes import wintypes
            self.assertEqual(call.argtypes, [wintypes.DWORD])
            self.assertIs(call.restype, wintypes.DWORD)
            self.assertEqual(call.call_args_list, [
                unittest.mock.call(power.ES_CONTINUOUS | power.ES_SYSTEM_REQUIRED),
                unittest.mock.call(power.ES_CONTINUOUS)])

    def test_windows_failure_logs_and_continues(self):
        for result in (0, OSError('private detail')):
            with self.subTest(result=type(result).__name__):
                call = Mock(return_value=result if result == 0 else None,
                            side_effect=result if isinstance(result, Exception) else None)
                notes = []
                with patch.object(ctypes, 'WinDLL', return_value=SimpleNamespace(
                        SetThreadExecutionState=call), create=True):
                    with power.keep_awake(platform='win32', active=True, log=notes.append):
                        pass
                self.assertEqual(len(notes), 1)
                self.assertNotIn('private detail', notes[0])

    def test_windows_release_failure_is_only_a_note(self):
        for failure in (0, OSError('private detail')):
            with self.subTest(failure=type(failure).__name__):
                call = Mock(side_effect=[1, failure])
                notes = []
                with patch.object(ctypes, 'WinDLL', return_value=SimpleNamespace(
                        SetThreadExecutionState=call), create=True):
                    with power.keep_awake(platform='win32', active=True, log=notes.append):
                        pass
                self.assertEqual(len(notes), 1)
                self.assertIn('release', notes[0])
                self.assertNotIn('private detail', notes[0])

    def test_windows_loader_failure_is_only_a_note(self):
        notes = []
        with patch.object(ctypes, 'WinDLL', side_effect=OSError('private detail'), create=True):
            with power.keep_awake(platform='win32', active=True, log=notes.append):
                pass
        self.assertEqual(len(notes), 1)
        self.assertNotIn('private detail', notes[0])

    def test_every_exit_releases(self):
        for error in (None, RuntimeError, KeyboardInterrupt, SystemExit):
            with self.subTest(error=error):
                release = Mock()
                with patch.object(power, '_acquire', return_value=release):
                    try:
                        with power.keep_awake(platform='darwin', active=True):
                            if error:
                                raise error()
                    except BaseException:
                        if error is None:
                            raise
                release.assert_called_once_with()

    def test_macos_caffeinate_follows_fusion_and_is_ended(self):
        child = Mock()
        with patch.object(power.subprocess, 'Popen', return_value=child) as popen:
            with power.keep_awake(platform='darwin', active=True):
                child.terminate.assert_not_called()
            args = popen.call_args[0][0]
            self.assertEqual(args[:3], ['caffeinate', '-i', '-w'])
            self.assertEqual(args[3], str(os.getpid()))
            child.terminate.assert_called_once_with()

    def test_macos_unavailable_is_only_a_note(self):
        notes = []
        with patch.object(power.subprocess, 'Popen', side_effect=OSError('private detail')):
            with power.keep_awake(platform='darwin', active=True, log=notes.append):
                pass
        self.assertEqual(len(notes), 1)
        self.assertNotIn('private detail', notes[0])
