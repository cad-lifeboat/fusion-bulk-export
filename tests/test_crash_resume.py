"""Crash recovery regressions using only synthetic files."""
import os
from pathlib import Path
import tempfile
import unittest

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
