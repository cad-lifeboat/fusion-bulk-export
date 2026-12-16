"""Stuck operating-system helpers must not strand the caller."""
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from tests.test_launcher import launcher
from fusion_bulk_export import lock, stalls


class ExternalHangTests(unittest.TestCase):
    def test_short_commands_have_limit_and_action(self):
        # fusion_running has its own limit and retries (test_one_shot).
        actions = [lambda: launcher.launch_fusion('Darwin'),
                   lambda: launcher.FusionProcess('Windows', None).kill(),
                   lambda: launcher.FusionProcess('Darwin', None).kill()]
        for action in actions:
            with self.subTest(action=action), patch.object(launcher.subprocess, 'run') as run:
                def hang(*args, **kwargs):
                    self.assertEqual(kwargs['timeout'], 30)
                    raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
                run.side_effect = hang
                with self.assertRaisesRegex(SystemExit, 'run the same command again'):
                    action()

    @unittest.skipIf(sys.platform == 'win32', 'ps is used on POSIX')
    def test_stuck_ps_keeps_identity_unknown(self):
        with patch.object(lock.subprocess, 'check_output') as run:
            def hang(*args, **kwargs):
                self.assertEqual(kwargs['timeout'], 1)
                raise subprocess.TimeoutExpired(args[0], 1)
            run.side_effect = hang
            self.assertIsNone(lock.process_identity(123))

    def test_stuck_mutex_gives_action(self):
        with patch.object(lock, '_MUTEX') as mutex:
            mutex.acquire.return_value = False
            with self.assertRaisesRegex(lock.FolderBusy, 'Wait for the other export'):
                with lock.takeover_guard('unused'):
                    self.fail('entered busy guard')
            mutex.acquire.assert_called_once_with(timeout=lock.GUARD_SECONDS)

    @unittest.skipIf(sys.platform == 'win32', 'POSIX file lock')
    def test_stuck_file_lock_waits_only_briefly(self):
        import fcntl
        with patch.object(fcntl, 'flock', side_effect=BlockingIOError) as acquire, \
                patch.object(lock, 'GUARD_SECONDS', 0.2):
            with self.assertRaisesRegex(lock.FolderBusy, 'run again'):
                with lock._file_guard(Mock()):
                    self.fail('entered busy guard')
            self.assertTrue(acquire.call_args.args[1] & fcntl.LOCK_NB)

    def test_stuck_event_sender_does_not_hold_main_thread(self):
        meter = stalls.StallMeter(Mock())
        meter.thread = Mock(ident=1)
        meter.stop()
        meter.thread.join.assert_called_once_with(timeout=0)

    def test_release_test_runner_has_limit(self):
        from tests.test_release import release
        from pathlib import Path
        with patch.object(release.tempfile, 'TemporaryDirectory') as temporary, patch.object(
                release.subprocess, 'call') as call:
            temporary.return_value.__enter__.return_value = 'unused'
            call.side_effect = subprocess.TimeoutExpired('tests', 1800)
            with self.assertRaises(subprocess.TimeoutExpired):
                release.run_tests(Path('.'))
            self.assertEqual(call.call_args.kwargs['timeout'], 1800)

    def test_benchmark_has_limit_and_action(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location('bench_check', Path('scripts/bench_check.py'))
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        args = Mock(designs=1, size_mib=0, parallel_workers=None)
        with patch.object(bench, 'build'), patch.object(bench.subprocess, 'check_output') as call:
            call.side_effect = subprocess.TimeoutExpired('sample', 3600)
            with self.assertRaisesRegex(SystemExit, 'Try fewer designs'):
                bench.measure(Path('.'), Mock(), args)
            self.assertEqual(call.call_args.kwargs['timeout'], 3600)

    def test_stuck_caffeinate_has_limit_and_action(self):
        from fusion_bulk_export import power
        notes = []
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('caffeinate', 5)
        with patch.object(power.subprocess, 'Popen', return_value=child):
            with power.keep_awake(platform='darwin', active=True, log=notes.append):
                pass
        child.wait.assert_called_once_with(5)
        self.assertIn('close Fusion', notes[0])

    def test_stuck_progress_printer_does_not_hold_script(self):
        with patch.object(launcher.sys, 'stdout') as output, patch.object(
                launcher.threading, 'Thread') as thread:
            output.isatty.return_value = True
            with launcher.check_progress():
                pass
            thread.return_value.join.assert_called_once_with(timeout=0)

    def test_release_timeout_message_says_what_to_do(self):
        from tests.test_release import release
        import contextlib
        import io
        message = io.StringIO()
        with patch.object(release, 'prepare', side_effect=subprocess.TimeoutExpired('tests', 1800)), \
                contextlib.redirect_stderr(message):
            self.assertEqual(release.main(['prepare', '1.2.3']), 1)
        self.assertIn('Run the tests again before releasing', message.getvalue())
