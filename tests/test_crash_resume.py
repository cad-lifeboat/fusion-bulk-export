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
                (self.root / 'manifest.json').write_text(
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
        with mock.patch('fusion_bulk_export.core.os.replace', side_effect=sharing):
            atomic_write(path, {'new': True})
        self.assertEqual(len(calls), 3)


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
        import time
        import threading
        from unittest import mock
        from fusion_bulk_export.lock import FolderLock, FolderBusy
        (self.root / 'export.lock').write_text(json.dumps(dict(
            pid=1, host=socket.gethostname(), started=0)))
        gate = threading.Barrier(2)
        winners = []
        locks = [FolderLock(self.root), FolderLock(self.root)]
        original = FolderLock.stale
        def slow_stale(lock):
            result = original(lock)
            time.sleep(0.05 if lock is locks[0] else 0.15)
            return result
        def run(lock):
            gate.wait()
            try:
                lock.acquire()
                winners.append(lock)
            except FolderBusy:
                pass
        with mock.patch.object(FolderLock, 'stale', slow_stale):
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
