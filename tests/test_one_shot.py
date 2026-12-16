"""Uncertain observations must not authorize a second export."""
import errno
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests.test_launcher import launcher
from tests.test_install import install
from tests import fake_adsk

fake_adsk.install()
from fusion_bulk_export import lock


class OneShotTests(unittest.TestCase):
    def test_process_query_error_then_running(self):
        for name, bad, good in (
                ('Darwin', NS(returncode=2), NS(returncode=0)),
                ('Windows', NS(returncode=1, stdout=''), NS(returncode=0, stdout='Fusion360.exe'))):
            with self.subTest(name=name), patch.object(launcher.subprocess, 'run', side_effect=[bad, good]), \
                    patch.object(launcher.time, 'sleep'):
                self.assertTrue(launcher.fusion_running(name))

    def test_clear_absence_is_immediate(self):
        with patch.object(launcher.subprocess, 'run', return_value=NS(returncode=1)) as run, \
                patch.object(launcher.time, 'sleep') as sleep:
            self.assertFalse(launcher.fusion_running('Darwin'))
            self.assertEqual(run.call_count, 1)
            sleep.assert_not_called()

    def test_persistent_query_failure_is_not_absence(self):
        with patch.object(launcher.subprocess, 'run', return_value=NS(returncode=2)) as run, \
                patch.object(launcher.time, 'sleep'):
            with self.assertRaises(SystemExit):
                launcher.fusion_running('Darwin')
            self.assertEqual(run.call_count, 3)

    def test_unknown_process_error_is_not_dead(self):
        with patch.object(lock.sys, 'platform', 'darwin'), \
                patch.object(lock.os, 'kill', side_effect=OSError(errno.EIO, 'temporary')):
            self.assertTrue(lock.process_alive(123))

    def test_busy_heartbeat_can_be_read_after_partial_write(self):
        beat = unittest.mock.Mock()
        beat.stat.return_value = NS(st_mtime=100)
        beat.read_text.side_effect = ['{', '{"busy": "job"}']
        with patch('time.sleep'):
            self.assertTrue(install.read_busy(beat, now=100))

    def test_unreadable_heartbeat_does_not_authorize_install(self):
        beat = unittest.mock.Mock()
        beat.stat.return_value = NS(st_mtime=100)
        beat.read_text.side_effect = PermissionError()
        with patch('time.sleep'):
            with self.assertRaises(SystemExit):
                install.read_busy(beat, now=100)

    def test_exporting_retries_partial_busy_heartbeat(self):
        beat = unittest.mock.Mock()
        beat.stat.return_value = NS(st_mtime=100)
        beat.read_text.side_effect = ['{', '{"busy": "job"}']
        installed = unittest.mock.Mock()
        installed.__truediv__ = unittest.mock.Mock(return_value=beat)
        with patch('time.sleep'):
            self.assertTrue(launcher.exporting(installed, now=100))

    def test_lock_stat_error_is_not_stale(self):
        owner = lock.FolderLock('unused')
        with patch.object(owner, 'facts', return_value=None), \
                patch.object(lock.os, 'stat', side_effect=PermissionError()):
            self.assertFalse(owner.stale())

    def test_windows_unknown_error_is_not_dead(self):
        import ctypes
        kernel = unittest.mock.Mock()
        kernel.OpenProcess.return_value = 0
        kernel.GetLastError.return_value = 8  # out of memory, not invalid pid
        with patch.object(lock.sys, 'platform', 'win32'), \
                patch.object(ctypes, 'WinDLL', return_value=kernel, create=True):
            self.assertTrue(lock.process_alive(123))

    def test_queued_job_with_inaccessible_file_is_not_canceled(self):
        from fusion_bulk_export.jobs import Service
        service = unittest.mock.Mock()
        service._withdraw_errors = {}
        service.cancel_path.return_value.exists.return_value = False
        service.job_path.return_value.stat.side_effect = PermissionError()
        service.job_path.return_value.exists.return_value = False
        self.assertIsNone(Service.withdraw(service, 'id', {}))
        service.finish.assert_not_called()

    def test_deferred_job_returns_from_main_thread(self):
        from fusion_bulk_export.jobs import Service
        service = unittest.mock.Mock()
        service._withdraw_errors = {}
        service.queue.return_value = [(None, 'id', {})]
        service.withdraw.return_value = None
        Service.handle(service, None, {})
        service.run.assert_not_called()
        self.assertEqual(service.queue.call_count, 2)

    def test_missing_heartbeat_is_immediate(self):
        beat = unittest.mock.Mock()
        beat.stat.side_effect = FileNotFoundError()
        with patch('time.sleep') as sleep:
            self.assertFalse(install.read_busy(beat))
            sleep.assert_not_called()

    def test_query_exception_then_clear_absence(self):
        for error in (OSError(), launcher.subprocess.TimeoutExpired('pgrep', 5)):
            with self.subTest(error=type(error).__name__), \
                    patch.object(launcher.subprocess, 'run', side_effect=[error, NS(returncode=1)]), \
                    patch('time.sleep') as sleep:
                self.assertFalse(launcher.fusion_running('Darwin'))
                sleep.assert_called_once_with(0.1)

    def test_clear_busy_heartbeat_does_not_wait(self):
        beat = unittest.mock.Mock()
        beat.stat.return_value = NS(st_mtime=100)
        beat.read_text.return_value = '{"busy": "job"}'
        with patch('time.sleep') as sleep:
            self.assertTrue(install.read_busy(beat, now=100))
            self.assertEqual(beat.read_text.call_count, 1)
            sleep.assert_not_called()

    def test_queued_job_read_errors_have_a_short_limit(self):
        from fusion_bulk_export.jobs import Service
        service = unittest.mock.Mock()
        service._withdraw_errors = {}
        service.cancel_path.return_value.exists.return_value = False
        service.job_path.return_value.stat.side_effect = PermissionError()
        self.assertIsNone(Service.withdraw(service, 'id', {}))
        self.assertIsNone(Service.withdraw(service, 'id', {}))
        self.assertTrue(Service.withdraw(service, 'id', {}))
        service.finish.assert_called_once()
        self.assertEqual(service.finish.call_args.args[1:3], ('failed', 'invalid_job'))

    def test_manifest_is_read_even_when_existence_probe_misses_it(self):
        import json
        import tempfile
        from pathlib import Path
        from fusion_bulk_export import core
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.json'
            path.write_text(json.dumps(dict(schema=core.SCHEMA, entries=[], runs=[dict(sentinel=1)])))
            original = core.os.path.exists
            with patch.object(core.os.path, 'exists', side_effect=lambda p: False if str(p) == str(path) else original(p)):
                exporter = core.Exporter(folder, NS())
            self.assertEqual(exporter.manifest['runs'][0], dict(sentinel=1))

    def test_failed_process_listing_cannot_identify_orphan_helpers(self):
        result = launcher.subprocess.CompletedProcess('ps', 1, stdout='300 AcCoreConsole -connectedWindow 200\n')
        with patch.object(launcher.subprocess, 'run', return_value=result):
            with self.assertRaises(launcher.subprocess.CalledProcessError):
                launcher.process_list('Darwin')

    def test_each_unreadable_queued_job_has_its_own_limit(self):
        from fusion_bulk_export.jobs import Service
        service = unittest.mock.Mock()
        service._withdraw_errors = {}
        service.cancel_path.return_value.exists.return_value = False
        service.job_path.return_value.stat.side_effect = PermissionError()
        for _ in range(2):
            self.assertIsNone(Service.withdraw(service, 'first', {}))
            self.assertIsNone(Service.withdraw(service, 'second', {}))
        self.assertTrue(Service.withdraw(service, 'first', {}))
        self.assertTrue(Service.withdraw(service, 'second', {}))
        self.assertEqual(service.finish.call_count, 2)
