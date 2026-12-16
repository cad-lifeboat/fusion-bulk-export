"""Crash recovery regressions using only synthetic files."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_hardening import Base
from tests import fake_adsk as fake
from fusion_bulk_export.journal import Journal


class JournalCrashTests(unittest.TestCase):
    def test_torn_utf8_tail_preserves_complete_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.journal'
            journal = Journal(path)
            journal.append({'key': 'first'})
            with path.open('ab') as stream:
                stream.write(b'{"entry":{"key":"\xe2\x82')
            self.assertEqual(journal.read(), [{'key': 'first'}])

    def test_append_after_torn_tail_is_replayable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.journal'
            path.write_bytes(b'{"entry":')
            journal = Journal(path)
            journal.append({'key': 'next'})
            self.assertEqual(journal.read(), [{'key': 'next'}])


class JournalTailRecoveryTests(Base):
    def test_every_tail_cut_and_corruption_recovers_and_can_append(self):
        import random
        from fusion_bulk_export.core import Exporter

        path = self.root / 'manifest.journal'
        entries = [dict(key='finished-%d' % n, status='exported', files=[]) for n in range(5)]
        for entry in entries:
            Journal(path).append(entry)
        complete = path.read_bytes()
        # Include a multibyte name so cuts through UTF-8 are covered as well.
        tail = dict(key='tail', status='exported', files=[], name='Synthetic \u20ac')
        Journal(path).append(tail)
        last = path.read_bytes()[len(complete):]
        earlier = entries
        cases = [(last[:cut], cut > 0, False) for cut in range(len(last) - 1)]
        # A complete JSON object without its newline is still a complete entry.
        cases.append((last[:-1], False, True))
        rng = random.Random(418)
        for position in rng.sample(range(len(last) - 1), 8):
            damaged = bytearray(last)
            damaged[position] = 0xff
            cases.append((bytes(damaged), True, False))
        # Valid JSON with an invalid key used to crash replay with TypeError.
        cases.append((b'{"entry":{"key":[]}}\n', True, False))
        cases.append((b'{"entry":{"key":{}}}\n', True, False))
        # JSON can also raise RecursionError rather than ValueError.
        cases.append((b'[' * 2000 + b'0' + b']' * 2000 + b'\n', True, False))
        following = dict(key='following', status='exported', files=[])
        for index, (damaged, logs_damage, tail_complete) in enumerate(cases):
            with self.subTest(case=index):
                path.write_bytes(complete + damaged)
                with patch.object(Exporter, 'log') as log:
                    recovered = Exporter(self.root, self.adapter)
                expected = earlier + ([tail] if tail_complete else [])
                self.assertEqual(recovered.manifest['entries'], expected)
                if logs_damage:
                    log.assert_called_once_with('Journal recovery: ignored 1 damaged records.')
                else:
                    log.assert_not_called()
                recovered.journal.append(following)
                again = Exporter(self.root, self.adapter)
                self.assertEqual(again.manifest['entries'], expected + [following])
                # A normal checkpoint must also preserve recovery on the next run.
                again.save()
                self.assertEqual(Exporter(self.root, self.adapter).manifest['entries'],
                                 expected + [following])
                # Keep each damage experiment independent of the preceding checkpoint.
                for name in ('manifest.json', 'manifest.json.recovery'):
                    (self.root / name).write_text(
                        '{"schema":2,"runs":[],"entries":[]}', encoding='utf-8')


class ResumeIntegrityTests(Base):
    def test_replaced_file_with_same_size_and_time_is_exported_again(self):
        data = fake.data([fake.File('Part', 'part')])
        _, counts = self.run_export(data)
        entry = self.manifest['entries'][0]
        path = self.root / entry['files'][0]['path']
        before = path.stat()
        replacement = path.with_suffix('.replacement')
        replacement.write_bytes(b'x' * before.st_size)
        os.utime(str(replacement), ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(str(replacement), str(path))
        _, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(counts['up_to_date'], 0)

    def test_entry_without_identity_is_trusted_by_size_and_time_without_hashing(self):
        # Exports made before file identity was recorded must not all be hashed again.
        from unittest import mock
        from fusion_bulk_export import checks
        data = fake.data([fake.File('Part', 'part')])
        self.run_export(data)
        manifest_path = self.root / 'manifest.json'
        import json
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        for entry in manifest['entries']:
            for info in entry.get('files', []):
                for key in ('ctime_ns', 'inode', 'device'):
                    info.pop(key, None)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        with mock.patch.object(checks, 'file_sha256', side_effect=AssertionError('hashed')):
            _, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 0)
        self.assertEqual(counts['up_to_date'], 1)
        info = self.manifest['entries'][0]['files'][0]
        self.assertIn('inode', info)

class ManifestRecoveryTests(Base):
    def test_damaged_manifest_replays_journal_and_preserves_original(self):
        for damaged in (b'', b'{', b'not json', b'[]', b'{"schema":2,"entries":{},"runs":[]}'):
            with self.subTest(damaged=damaged):
                self.run_export(fake.data([fake.File('Part', 'part')]))
                entry = self.manifest['entries'][0]
                Journal(self.root / 'manifest.journal').append(entry)
                (self.root / 'manifest.json').write_bytes(damaged)
                _, counts = self.run_export(fake.data([fake.File('Part', 'part')]))
                self.assertEqual(counts['up_to_date'], 1)
                self.assertTrue(any(p.read_bytes() == damaged for p in self.root.glob('manifest.json.damaged-*')))

    def test_replace_retries_sharing_violation(self):
        from unittest import mock
        from fusion_bulk_export.core import atomic_write
        path = self.root / 'manifest.json'
        path.write_text('{"old":true}')
        replace = os.replace
        calls = []
        def sharing(source, target):
            calls.append(1)
            if len(calls) < 3:
                self.assertEqual(path.read_text(), '{"old":true}')
                raise PermissionError('open')
            replace(source, target)
        with mock.patch('fusion_bulk_export.core.os.replace', side_effect=sharing), mock.patch(
                'fusion_bulk_export.core.time.sleep') as sleep:
            atomic_write(path, {'new': True})
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep.call_args_list, [mock.call(0.05), mock.call(0.1)])


class LockRecoveryTests(unittest.TestCase):
    @patch('fusion_bulk_export.lock.socket.gethostname', return_value='remote')
    def test_remote_lock_is_kept_while_recent_and_taken_when_old(self, hostname):
        import json
        import socket
        from fusion_bulk_export.lock import FolderLock, FolderBusy
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'export.lock'
            remote = socket.gethostname() + '-other'
            path.write_text(json.dumps(dict(pid=123, host=remote, started=100)))
            with self.assertRaises(FolderBusy):
                FolderLock(folder, clock=lambda: 101).acquire()
            path.write_text(json.dumps(dict(pid=123, host=remote, started=0)))
            lock = FolderLock(folder, clock=lambda: 13 * 3600)
            lock.acquire()
            lock.release()

    def test_reused_pid_is_stale(self):
        import json
        import socket
        import time
        from unittest import mock
        from fusion_bulk_export.lock import FolderLock
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'export.lock'
            path.write_text(json.dumps(dict(pid=os.getpid() + 1, host=socket.gethostname(),
                                            started=time.time(), identity='previous')))
            with mock.patch('fusion_bulk_export.lock.process_alive', return_value=True), mock.patch(
                    'fusion_bulk_export.lock.process_identity', return_value='current', create=True):
                lock = FolderLock(folder)
                lock.acquire()
                lock.release()

class AdditionalRecoveryTests(Base):
    def test_no_journal_recovers_saved_manifest_copy(self):
        self.run_export(fake.data([fake.File('Part', 'part')]))
        (self.root / 'manifest.json').write_bytes(b'')
        _, counts = self.run_export(fake.data([fake.File('Part', 'part')]))
        self.assertEqual(counts['up_to_date'], 1)

    def test_simultaneous_stale_takeover_has_one_winner(self):
        import json
        import socket
        import threading
        from fusion_bulk_export.lock import FolderLock, FolderBusy
        (self.root / 'export.lock').write_text(json.dumps(dict(
            pid=1, host=socket.gethostname(), started=0)))
        gate = threading.Barrier(2)
        winners = []
        locks = [FolderLock(self.root), FolderLock(self.root)]
        # acquire() serializes stale inspection with takeover_guard. Starting
        # both contenders together exercises that guard without a timed delay.
        def run(lock):
            gate.wait()
            try:
                lock.acquire()
                winners.append(lock)
            except FolderBusy:
                pass
        threads = [threading.Thread(target=run, args=(lock,)) for lock in locks]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        try:
            self.assertEqual(len(winners), 1)
        finally:
            for lock in winners:
                lock.release()


class JournalDurabilityTests(unittest.TestCase):
    def test_replay_last_record_wins_and_is_idempotent(self):
        from fusion_bulk_export.journal import replay
        manifest = dict(entries=[dict(key='a', status='failed'), dict(key='b', status='done')])
        records = [dict(key='a', status='done'), dict(key='a', status='failed'),
                   dict(key='c', status='done')]
        for _ in range(2):
            self.assertEqual(replay(manifest, records), 3)
            self.assertEqual(manifest['entries'], [dict(key='b', status='done'),
                             dict(key='a', status='failed'), dict(key='c', status='done')])

    def test_malformed_records_do_not_hide_later_finished_items(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.journal'
            path.write_bytes(b'null\n[]\n{"entry":null}\n{"entry":{}}\ninvalid\n'
                             b'{"entry":{"key":"kept","status":"done"}}\n')
            self.assertEqual(Journal(path).read(), [dict(key='kept', status='done')])

    def test_sync_failure_is_reported_and_record_remains_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = Journal(Path(folder) / 'manifest.journal')
            with patch('fusion_bulk_export.journal.os.fsync', side_effect=OSError('sync failed')):
                with self.assertRaises(OSError):
                    journal.append(dict(key='a'))
            self.assertEqual(journal.read(), [dict(key='a')])


class LockFallbackTests(unittest.TestCase):
    def test_exclusive_create_fallback_preserves_existing_lock(self):
        from fusion_bulk_export.lock import FolderLock
        with tempfile.TemporaryDirectory() as folder:
            lock = FolderLock(folder)
            path = Path(lock.path)
            path.write_bytes(b'existing owner')
            with patch('fusion_bulk_export.lock.os.link', side_effect=NotImplementedError):
                with self.assertRaises(FileExistsError):
                    lock.create(b'contender')
            self.assertEqual(path.read_bytes(), b'existing owner')
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_exclusive_create_fallback_writes_complete_facts(self):
        from fusion_bulk_export.lock import FolderLock
        with tempfile.TemporaryDirectory() as folder:
            lock = FolderLock(folder)
            with patch('fusion_bulk_export.lock.os.link', side_effect=OSError('unsupported')):
                lock.create(b'{"pid":123}')
            self.assertEqual(lock.facts(), dict(pid=123))
            self.assertEqual(list(Path(folder).iterdir()), [Path(lock.path)])

    @unittest.skipUnless(os.name == 'posix', 'requires flock')
    def test_unavailable_guard_fails_closed_and_can_be_retried(self):
        import errno
        from fusion_bulk_export.lock import FolderLock

        with tempfile.TemporaryDirectory() as folder:
            lock = FolderLock(folder)
            with patch('fcntl.flock', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
                with self.assertRaises(OSError):
                    lock.acquire()
            self.assertFalse(lock.held)
            self.assertFalse(Path(lock.path).exists())
            lock.acquire()
            before = Path(lock.path).read_bytes()
            with patch('fcntl.flock', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
                with self.assertRaises(OSError):
                    FolderLock(folder).acquire()
            self.assertEqual(Path(lock.path).read_bytes(), before)
            lock.release()
            self.assertFalse(Path(lock.path).exists())

    def test_unknown_process_identity_does_not_steal_live_lock(self):
        import json
        import socket
        from fusion_bulk_export.lock import FolderLock
        with tempfile.TemporaryDirectory() as folder:
            lock = FolderLock(folder, clock=lambda: 101)
            Path(lock.path).write_text(json.dumps(dict(pid=os.getpid() + 1,
                                      host=socket.gethostname(), started=100, identity='old')))
            with patch('fusion_bulk_export.lock.process_identity', return_value=None), patch(
                    'fusion_bulk_export.lock.process_alive', return_value=True):
                self.assertFalse(lock.stale())


class RecoverySaveOrderingTests(Base):
    def test_failed_recovery_copy_keeps_journal_for_next_run(self):
        from fusion_bulk_export.core import Exporter
        data = fake.data([fake.File('Part', 'part')])
        self.run_export(data)
        entry = self.manifest['entries'][0]
        journal = Journal(self.root / 'manifest.journal')
        journal.append(entry)
        exporter = Exporter(self.root, self.adapter)
        with patch('fusion_bulk_export.core.shutil.copyfile', side_effect=OSError('copy failed')):
            with self.assertRaises(OSError):
                exporter.save()
        self.assertEqual(journal.read(), [entry])
        _, counts = self.run_export(data)
        self.assertEqual(counts['up_to_date'], 1)
        self.assertEqual(counts['exported'], 0)


class ProcessCrashTests(Base):
    @unittest.skipUnless(os.name == 'posix', 'requires SIGKILL')
    def test_killed_owner_is_hidden_then_recovered_by_export(self):
        import subprocess
        import sys
        from fusion_bulk_export.lock import FolderLock, FolderBusy
        from fusion_bulk_export.checks import check_folder
        from tests.test_timing import launcher

        data = fake.data([fake.File('Part', 'part')])
        self.run_export(data)
        child = subprocess.Popen([sys.executable, '-u', '-c',
            "import sys, time; import tests; "
            "from fusion_bulk_export.lock import FolderLock; "
            "from pathlib import Path; import json; "
            "lock = FolderLock(sys.argv[1]); lock.acquire(); "
            "Path(sys.argv[1], 'progress.json').write_text("
            "json.dumps(dict(step='open', started=time.time()))); "
            "print('ready', flush=True); sys.stdin.read()", str(self.root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            before = (self.root / 'export.lock').read_bytes()
            with self.assertRaises(FolderBusy):
                FolderLock(self.root).acquire()
            self.assertEqual((self.root / 'export.lock').read_bytes(), before)
            self.assertIsNotNone(launcher.live_progress(self.root))
            self.assertEqual(check_folder(self.root)['failed_checks'], 0)
            child.kill()
            child.wait(timeout=10)
            facts = {}
            self.assertFalse(any(line.startswith('Current step:')
                                 for line in launcher.summary(self.root, facts)))
            self.assertNotIn('current_step', facts)
            self.assertEqual((self.root / 'export.lock').read_bytes(), before)
            self.assertEqual(check_folder(self.root)['failed_checks'], 0)
            _, counts = self.run_export(data)
            self.assertEqual(counts['up_to_date'], 1)
            self.assertFalse((self.root / 'export.lock').exists())
            self.assertIsNone(launcher.live_progress(self.root))
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)

    @unittest.skipUnless(os.name == 'posix', 'requires process suspension')
    def test_running_and_suspended_old_owner_blocks_export_without_hard_links(self):
        import signal
        import subprocess
        import sys
        from fusion_bulk_export.lock import FolderBusy

        # The guard lives on the local temporary filesystem, even when the output
        # filesystem offers neither advisory locks nor hard links.
        child = subprocess.Popen([sys.executable, '-u', '-c',
            "import sys; import tests; from unittest.mock import patch; "
            "from fusion_bulk_export.lock import FolderLock; "
            "p = patch('fusion_bulk_export.lock.os.link', side_effect=OSError('unsupported')); "
            "p.start(); lock = FolderLock(sys.argv[1], clock=lambda: 0); lock.acquire(); "
            "print('ready', flush=True); sys.stdin.read(); lock.release()", str(self.root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            before = (self.root / 'export.lock').read_bytes()
            data = fake.data([fake.File('Part', 'part')])
            for suspended in (False, True):
                if suspended:
                    os.kill(child.pid, signal.SIGSTOP)
                    _, state = os.waitpid(child.pid, os.WUNTRACED)
                    self.assertTrue(os.WIFSTOPPED(state))
                with patch('fusion_bulk_export.lock.os.link', side_effect=OSError('unsupported')):
                    with self.assertRaises(FolderBusy):
                        self.run_export(data)
                self.assertEqual((self.root / 'export.lock').read_bytes(), before)
                self.assertFalse((self.root / 'manifest.json').exists())
            child.kill()
            child.wait(timeout=10)
            with patch('fusion_bulk_export.lock.os.link', side_effect=OSError('unsupported')):
                _, counts = self.run_export(data)
            self.assertEqual(counts['exported'], 1)
            self.assertFalse((self.root / 'export.lock').exists())
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)

    def test_real_processes_racing_for_dead_lock_have_one_writer(self):
        import json
        import socket
        import subprocess
        import sys

        (self.root / 'export.lock').write_text(json.dumps(dict(
            pid=-1, host=socket.gethostname(), started=0)))
        script = """
import sys
import tests
from unittest.mock import patch
from fusion_bulk_export.lock import FolderLock, FolderBusy
lock = FolderLock(sys.argv[1])
sys.stdin.readline()
with patch('fusion_bulk_export.lock.os.link', side_effect=OSError('unsupported')):
    try:
        lock.acquire()
    except FolderBusy:
        print('busy', flush=True)
    else:
        print('writer', flush=True)
        sys.stdin.readline()
        lock.release()
"""
        children = [subprocess.Popen([sys.executable, '-u', '-c', script, str(self.root)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True) for _ in range(2)]
        try:
            for child in children:
                child.stdin.write('start\n')
                child.stdin.flush()
            states = [child.stdout.readline().strip() for child in children]
            self.assertEqual(sorted(states), ['busy', 'writer'])
            self.assertTrue((self.root / 'export.lock').exists())
            for child in children:
                child.communicate(input='release\n', timeout=10)
                self.assertEqual(child.returncode, 0)
            self.assertFalse((self.root / 'export.lock').exists())
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=10)

    def test_reused_pid_of_real_unrelated_process_allows_export(self):
        import json
        import socket
        import subprocess
        import sys
        import time
        from fusion_bulk_export.lock import process_identity

        child = subprocess.Popen([sys.executable, '-u', '-c',
            "import sys; print('ready', flush=True); sys.stdin.read()"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            if not process_identity(child.pid):
                self.skipTest('process creation time unavailable')
            (self.root / 'export.lock').write_text(json.dumps(dict(
                pid=child.pid, host=socket.gethostname(), started=time.time(),
                identity='previous process creation time')))
            _, counts = self.run_export(fake.data([fake.File('Part', 'part')]))
            self.assertEqual(counts['exported'], 1)
            self.assertIsNone(child.poll())
            self.assertFalse((self.root / 'export.lock').exists())
        finally:
            child.communicate(input='', timeout=10)

    def test_remote_owner_respected_until_age_limit(self):
        import json
        import socket
        import time
        from fusion_bulk_export.lock import FolderBusy, STALE_SECONDS
        from fusion_bulk_export.checks import check_folder
        from tests.test_timing import launcher

        data = fake.data([fake.File('Part', 'part')])
        self.run_export(data)
        now = time.time()
        path = self.root / 'export.lock'
        owner = dict(pid=123, host=socket.gethostname() + '-other', started=now)
        path.write_text(json.dumps(owner))
        (self.root / 'progress.json').write_text(json.dumps(dict(step='open', started=now)))
        with patch('fusion_bulk_export.lock.process_alive', side_effect=AssertionError('remote PID')):
            with self.assertRaises(FolderBusy):
                self.run_export(data)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), owner)
            self.assertIsNotNone(launcher.live_progress(self.root))
            self.assertEqual(check_folder(self.root)['failed_checks'], 0)
            owner['started'] = now - STALE_SECONDS - 1
            path.write_text(json.dumps(owner))
            self.assertIsNone(launcher.live_progress(self.root))
            _, counts = self.run_export(data)
        self.assertEqual(counts['up_to_date'], 1)
        self.assertFalse(path.exists())


class WindowsProcessTests(unittest.TestCase):
    def test_exit_checks_keep_full_width_handles_and_close_them(self):
        import ctypes
        from types import SimpleNamespace
        from unittest.mock import Mock
        from fusion_bulk_export.lock import process_alive

        handle = 2 ** 40 + 123
        kernel = SimpleNamespace(OpenProcess=Mock(return_value=handle),
                                 GetExitCodeProcess=Mock(), CloseHandle=Mock(),
                                 GetLastError=Mock(return_value=87))
        with patch('fusion_bulk_export.lock.sys.platform', 'win32'), patch.object(
                ctypes, 'WinDLL', Mock(return_value=kernel), create=True):
            for code, success, expected in ((259, True, True), (0, True, False), (0, False, True)):
                with self.subTest(code=code, success=success):
                    def exit_code(value, pointer):
                        self.assertEqual(value, handle)
                        pointer._obj.value = code
                        return success
                    kernel.GetExitCodeProcess.side_effect = exit_code
                    self.assertEqual(process_alive(123), expected)
                    self.assertEqual(kernel.GetExitCodeProcess.argtypes,
                                     [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)])
                    self.assertEqual(kernel.CloseHandle.argtypes, [ctypes.c_void_p])
                    kernel.CloseHandle.assert_called_with(handle)
            kernel.OpenProcess.return_value = 0
            for error, expected in ((5, True), (87, False)):
                kernel.GetLastError.return_value = error
                self.assertEqual(process_alive(123), expected)
            kernel.OpenProcess.side_effect = OSError('unavailable')
            self.assertTrue(process_alive(123))

    def test_real_processes(self):
        # On every system, with no fake: this one runs, a finished child does not.
        import subprocess
        import sys
        from fusion_bulk_export.lock import process_alive, process_identity
        self.assertTrue(process_alive(os.getpid()))
        self.assertTrue(process_identity(os.getpid()))
        child = subprocess.Popen([sys.executable, '-c', ''])
        child.wait(timeout=60)
        self.assertFalse(process_alive(child.pid))


class InterruptedStatusTests(Base):
    def test_crash_snapshots_check_and_resume(self):
        import contextlib
        import io
        import json
        import socket
        from scripts import autorun
        from fusion_bulk_export import checks

        data = fake.data([fake.File('Synthetic', 'synthetic')])
        for damage in ('journal', 'manifest', 'staging', 'result'):
            with self.subTest(damage=damage):
                self.run_export(data)
                manifest_path = self.root / 'manifest.json'
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                entry = manifest['entries'][0]
                manifest['runs'][-1]['finished'] = None
                # A dead process leaves its lock; a stale result from an earlier run
                # must not hide this evidence either.
                (self.root / 'export.lock').write_text(json.dumps(
                    dict(pid=0, host=socket.gethostname(), started=0)))
                if damage == 'journal':
                    manifest['entries'] = []
                    manifest_path.write_text(json.dumps(manifest))
                    Journal(self.root / 'manifest.journal').append(entry)
                    with (self.root / 'manifest.journal').open('ab') as stream:
                        stream.write(b'{"entry":')
                elif damage == 'manifest':
                    (self.root / 'manifest.json.recovery').write_text(json.dumps(manifest))
                    manifest_path.write_text('{')
                elif damage == 'staging':
                    folder = self.root / '.staging'
                    folder.mkdir(exist_ok=True)
                    (folder / 'unfinished.step').write_bytes(b'ISO-10303-21;')
                # Missing autorun-result is normal for a process that died.
                text = '\n'.join(autorun.summary(self.root))
                self.assertIn(autorun.INTERRUPTED_EXPORT_LINE, text)
                captured = io.StringIO()
                with contextlib.redirect_stdout(captured):
                    code = autorun.check(self.root)
                self.assertEqual(code, 0)
                self.assertIn(autorun.INTERRUPTED_EXPORT_LINE, captured.getvalue())
                self.assertIn('0 missing file', captured.getvalue())
                recovered = checks.read_manifest(self.root)
                self.assertEqual(len(recovered['entries']), 1)
                _, counts = self.run_export(data)
                self.assertEqual(counts['up_to_date'], 1)
                self.assertEqual(len(self.manifest['entries']), 1)
                self.assertFalse(autorun.export_interrupted(self.root))
                self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)

    def test_live_export_is_not_reported_as_interrupted(self):
        from scripts import autorun
        from fusion_bulk_export.lock import FolderLock
        lock = FolderLock(self.root)
        lock.acquire()
        try:
            self.assertFalse(autorun.export_interrupted(self.root))
        finally:
            lock.release()

    def test_recorded_half_written_file_fails_check_then_is_reexported(self):
        from fusion_bulk_export import checks
        data = fake.data([fake.File('Synthetic', 'synthetic')])
        self.run_export(data)
        info = self.manifest['entries'][0]['files'][0]
        (self.root / info['path']).write_bytes(b'incomplete')
        self.assertGreater(checks.check_folder(self.root)['failed_checks'], 0)
        _, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(len(self.manifest['entries']), 1)
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)

    def test_unrecorded_published_file_is_preserved_on_resume(self):
        # Ownership cannot be inferred from a filename. Keep the existing safeguard:
        # an output published before its journal record is treated as an unowned file.
        import json
        data = fake.data([fake.File('Synthetic', 'synthetic')])
        self.run_export(data)
        original = {self.root / info['path']: (self.root / info['path']).read_bytes()
                    for info in self.manifest['entries'][0]['files']}
        path = self.root / 'manifest.json'
        manifest = json.loads(path.read_text(encoding='utf-8'))
        manifest['entries'] = []
        manifest['runs'][-1]['finished'] = None
        path.write_text(json.dumps(manifest))
        _, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(len(self.manifest['entries']), 1)
        for output, content in original.items():
            self.assertEqual(output.read_bytes(), content)
        resumed = {self.root / info['path'] for info in self.manifest['entries'][0]['files']}
        self.assertTrue(resumed.isdisjoint(original))


class JournalRecoveryMatrixTests(Base):
    def assert_recorded(self, count):
        from fusion_bulk_export import checks
        from tests.test_launcher import launcher
        entries = checks.read_manifest(self.root)['entries']
        self.assertEqual(len(entries), count)
        self.assertEqual(len({e['key'] for e in entries}), count)
        self.assertIn('Designs in this folder: %d saved' % count,
                      '\n'.join(launcher.summary(self.root)))

    def test_torn_tail_and_missing_file_are_retried_without_duplicates(self):
        data = fake.data([fake.File('Synthetic', 'one'), fake.File('Synthetic two', 'two')])
        self.run_export(data)
        entries = self.manifest['entries']
        journal = Journal(self.root / 'manifest.journal')
        for entry in entries:
            journal.append(entry)
        with journal.path.open('ab') as stream:
            stream.write(b'{"entry":')
        # Simulate a lost file by moving it aside, retaining it for inspection.
        path = self.root / entries[0]['files'][0]['path']
        path.rename(path.with_suffix('.missing'))
        _, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['up_to_date']), (1, 1))
        self.assert_recorded(2)

    def test_older_backup_uses_newer_checkpoint_before_journal_replay(self):
        data = fake.data([fake.File('Synthetic', 'one')])
        self.run_export(data)
        old = (self.root / 'manifest.json').read_bytes()
        data = fake.data([fake.File('Synthetic', 'one'), fake.File('Synthetic two', 'two')])
        self.run_export(data)
        (self.root / 'manifest.json').write_bytes(old)
        self.assert_recorded(2)
        _, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 2))
        self.assert_recorded(2)

    def test_versions_share_journal_entry_format(self):
        import json
        data = fake.data([fake.File('Synthetic', 'one')])
        self.run_export(data)
        entry = self.manifest['entries'][0]
        for version in ('0.4.2', '99.0.0'):
            with self.subTest(version=version):
                manifest = dict(self.manifest, entries=[])
                manifest['exporter'] = dict(name='FusionBulkExport', version=version)
                (self.root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                Journal(self.root / 'manifest.journal').append(entry)
                self.assert_recorded(1)
                _, counts = self.run_export(data)
                self.assertEqual((counts['exported'], counts['up_to_date']), (0, 1))
                self.assert_recorded(1)

    def test_restart_on_either_side_of_manifest_swap(self):
        from fusion_bulk_export import core
        data = fake.data([fake.File('Synthetic', 'one'), fake.File('Synthetic two', 'two')])
        self.run_export(data)
        for after_swap in (False, True):
            with self.subTest(after_swap=after_swap):
                exporter = core.Exporter(self.root, self.adapter)
                for entry in exporter.manifest['entries']:
                    exporter.journal.append(entry)
                replace = core.replace_manifest

                def killed(source, target):
                    if Path(target) == exporter.manifest_path:
                        if after_swap:
                            replace(source, target)
                        raise KeyboardInterrupt('simulated process death')
                    replace(source, target)

                with patch.object(core, 'replace_manifest', side_effect=killed):
                    with self.assertRaises(KeyboardInterrupt):
                        exporter.save()
                self.assert_recorded(2)
                _, counts = self.run_export(data)
                self.assertEqual((counts['exported'], counts['up_to_date']), (0, 2))
                self.assert_recorded(2)

    def test_100000_records_replay_and_status(self):
        import json
        import time
        from fusion_bulk_export.core import Exporter
        # Batch the fixture write: this measures recovery, not 100,000 fsync calls.
        (self.root / 'manifest.json').write_text(
            json.dumps(dict(schema=2, entries=[], runs=[])), encoding='utf-8')
        with (self.root / 'manifest.journal').open('w', encoding='utf-8') as stream:
            for n in range(100000):
                stream.write(json.dumps(dict(entry=dict(key=str(n), id=str(n),
                                                       kind='design', status='done', files=[]))) + '\n')
        started = time.perf_counter()
        exporter = Exporter(self.root, self.adapter)
        elapsed = time.perf_counter() - started
        self.assertEqual(exporter.replayed, 100000)
        self.assert_recorded(100000)
        exporter.save()
        self.assert_recorded(100000)
        from fusion_bulk_export import checks
        started = time.perf_counter()
        with patch.object(checks, 'newer_recovery', side_effect=lambda root, manifest: manifest):
            checks.read_manifest(self.root)
        baseline = time.perf_counter() - started
        started = time.perf_counter()
        checks.read_manifest(self.root)
        checkpoint_read = time.perf_counter() - started
        print('Journal recovery: 100000 records in %.3f seconds' % elapsed)
        print('100000-entry manifest read: baseline %.3f seconds; recovery check %.3f seconds'
              % (baseline, checkpoint_read))


class JournalEdgeReplayTests(Base):
    assert_recorded = JournalRecoveryMatrixTests.assert_recorded
    # Keep this matrix independent of the larger recovery benchmark above.
    def test_removed_account_item_and_duplicate_records_keep_saved_counts(self):
        data = fake.data([fake.File('Synthetic', 'one'), fake.File('Synthetic two', 'two')])
        self.run_export(data)
        entries = self.manifest['entries']
        for entry in entries + entries:
            Journal(self.root / 'manifest.journal').append(entry)
        self.assert_recorded(2)
        _, counts = self.run_export(fake.data([fake.File('Synthetic', 'one')]))
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 1))
        # A missing account item remains a local backup; it must not be opened or discarded.
        self.assert_recorded(2)
        _, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 2))

    def test_schema_one_journal_without_new_optional_fields(self):
        import json
        data = fake.data([fake.File('Synthetic', 'one')])
        self.run_export(data)
        entry = self.manifest['entries'][0]
        for info in entry['files']:
            for field in ('inode', 'device', 'ctime_ns'):
                info.pop(field, None)
        baseline = dict(schema=1, entries=[], runs=[])
        for name in ('manifest.json', 'manifest.json.recovery'):
            (self.root / name).write_text(json.dumps(baseline), encoding='utf-8')
        Journal(self.root / 'manifest.journal').append(entry)
        self.assert_recorded(1)
        _, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 1))
        self.assertEqual(self.manifest['schema'], 2)
        self.assert_recorded(1)

    def test_crash_before_and_after_each_checkpoint_operation(self):
        import json
        from fusion_bulk_export import core
        data = fake.data([fake.File('Synthetic', 'one')])
        self.run_export(data)
        entry = self.manifest['entries'][0]
        baseline = json.dumps(dict(schema=2, entries=[], runs=[]))
        operations = ((core, 'atomic_write', 1), (core.shutil, 'copyfile', 1),
                      (core.os, 'fsync', 1), (core.os, 'fsync', 2),
                      (core, 'replace_manifest', 1), (core, 'replace_manifest', 2),
                      (Journal, 'clear', 1))
        for owner, name, occurrence in operations:
            for after in (False, True):
                with self.subTest(operation=name, occurrence=occurrence, after=after):
                    for filename in ('manifest.json', 'manifest.json.recovery'):
                        (self.root / filename).write_text(baseline, encoding='utf-8')
                    journal = Journal(self.root / 'manifest.journal')
                    journal.append(entry)
                    exporter = core.Exporter(self.root, self.adapter)
                    operation = getattr(owner, name)

                    calls = 0

                    def crash(*args, **kwargs):
                        nonlocal calls
                        calls += 1
                        if calls != occurrence:
                            return operation(*args, **kwargs)
                        if after:
                            operation(*args, **kwargs)
                        raise KeyboardInterrupt('simulated process death')

                    with patch.object(owner, name, side_effect=crash, autospec=True):
                        with self.assertRaises(KeyboardInterrupt):
                            exporter.save()
                    self.assert_recorded(1)
                    _, counts = self.run_export(data)
                    self.assertEqual((counts['exported'], counts['up_to_date']), (0, 1))
                    self.assert_recorded(1)

    def test_crash_after_append_before_periodic_save(self):
        import json
        from fusion_bulk_export import core
        data = fake.data([fake.File('Synthetic', 'one')])
        self.run_export(data)
        entry = self.manifest['entries'][0]
        baseline = json.dumps(dict(schema=2, entries=[], runs=[]))
        for name in ('manifest.json', 'manifest.json.recovery'):
            (self.root / name).write_text(baseline, encoding='utf-8')
        exporter = core.Exporter(self.root, self.adapter)
        exporter.unsaved = core.SAVE_EVERY_ITEMS - 1
        with patch.object(exporter, 'save', side_effect=KeyboardInterrupt('simulated process death')):
            with self.assertRaises(KeyboardInterrupt):
                exporter.record(entry)
        self.assert_recorded(1)
        _, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 1))
        self.assert_recorded(1)
