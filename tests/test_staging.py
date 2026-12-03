"""Staged output availability and atomic moves into place."""
import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import staging


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = staging.Staging(self.root)
        self.source = Path(self.stage.path('.f3d'))
        self.target = self.root / 'result.f3d'

    def test_existing_destination_can_be_replaced(self):
        self.source.write_bytes(b'export')
        self.target.write_bytes(b'truncated')
        self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'export')
        self.assertFalse(self.source.exists())

    def test_empty_output_is_not_published(self):
        self.source.touch()
        with patch.object(staging.time, 'sleep'), self.assertRaises(OSError):
            self.stage.place(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_delayed_output_and_extension_case(self):
        actual = self.source.with_suffix('.F3D')
        def finish(_):
            if not actual.exists():
                actual.write_bytes(b'complete')
        with patch.object(staging.time, 'sleep', side_effect=finish):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_readable_output_returns_without_waiting_or_scanning(self):
        self.source.write_bytes(b'complete')
        with patch.object(staging.time, 'sleep') as sleep, \
                patch.object(Path, 'iterdir', side_effect=AssertionError('unexpected scan')):
            self.stage.place(self.source, self.target)
        sleep.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_empty_output_can_finish_during_retry(self):
        self.source.touch()
        with patch.object(staging.time, 'sleep', side_effect=lambda _: self.source.write_bytes(b'complete')):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_cross_volume_disk_full_keeps_source_and_no_final(self):
        self.source.write_bytes(b'complete')
        with patch.object(staging.os, 'replace', side_effect=OSError(errno.EXDEV, 'cross-device')), \
                patch.object(staging.shutil, 'copyfile', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), b'complete')
        self.assertEqual(list(self.root.glob('*.partial')), [])

    def test_brief_publication_lock_is_retried(self):
        self.source.write_bytes(b'complete')
        replace = staging.os.replace
        calls = []
        def locked(source, target):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, 'locked')
            return replace(source, target)
        with patch.object(staging.os, 'replace', side_effect=locked), patch.object(staging.time, 'sleep'):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_missing_output_never_creates_final(self):
        with patch.object(staging.time, 'sleep'), self.assertRaises(OSError):
            self.stage.place(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_added_suffix_is_found(self):
        actual = self.source.with_name(self.source.stem + '_1.f3d')
        actual.write_bytes(b'complete')
        with patch.object(staging.time, 'sleep'):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_final_name_error_keeps_staged_output(self):
        self.source.write_bytes(b'complete')
        with patch.object(staging.os, 'replace', side_effect=OSError(errno.ENAMETOOLONG, 'long name')):
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.ENAMETOOLONG)
        self.assertEqual(self.source.read_bytes(), b'complete')

    def test_read_lock_is_retried(self):
        self.source.write_bytes(b'complete')
        original_open = open
        calls = []
        def locked(path, *args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, 'locked')
            return original_open(path, *args, **kwargs)
        with patch('builtins.open', side_effect=locked), patch.object(staging.time, 'sleep') as sleep:
            self.stage.place(self.source, self.target)
        sleep.assert_called_once_with(0.05)
        self.assertEqual(self.target.read_bytes(), b'complete')

    def test_cross_volume_partial_is_removed_after_disk_full(self):
        self.source.write_bytes(b'complete')
        self.target.write_bytes(b'previous')
        def full(source, partial):
            Path(partial).write_bytes(b'incomplete')
            raise OSError(errno.ENOSPC, 'full')
        with patch.object(staging.os, 'replace', side_effect=OSError(errno.EXDEV, 'cross-device')), \
                patch.object(staging.shutil, 'copyfile', side_effect=full):
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(self.source.read_bytes(), b'complete')
        self.assertEqual(list(self.root.glob('*.partial')), [])

    def test_cross_volume_final_name_error_cleans_partial(self):
        self.source.write_bytes(b'complete')
        errors = [OSError(errno.EXDEV, 'cross-device'), OSError(errno.ENAMETOOLONG, 'long name')]
        with patch.object(staging.os, 'replace', side_effect=errors):
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.ENAMETOOLONG)
        self.assertEqual(self.source.read_bytes(), b'complete')
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.glob('*.partial')), [])


class StagingSafetyTests(unittest.TestCase):
    setUp = StagingTests.setUp

    def test_cross_volume_success_flushes_before_publication(self):
        self.source.write_bytes(b'complete')
        self.target.write_bytes(b'previous')
        replace = staging.os.replace
        events = []
        def move(source, target):
            if Path(source).name == self.source.name:  # long_path may add a prefix
                raise OSError(errno.EXDEV, 'cross-device')
            events.append('publish')
            self.assertEqual(self.target.read_bytes(), b'previous')
            replace(source, target)
        with patch.object(staging.os, 'replace', side_effect=move), \
                patch.object(staging.os, 'fsync', side_effect=lambda _: events.append('flush')):
            self.assertEqual(self.stage.place(self.source, self.target), str(self.target))
        self.assertEqual(events, ['flush', 'publish'])
        self.assertEqual(self.target.read_bytes(), b'complete')
        self.assertFalse(self.source.exists())
        self.assertEqual(list(self.root.glob('*.partial')), [])

    def test_cross_volume_flush_failure_preserves_previous_export(self):
        self.source.write_bytes(b'complete')
        self.target.write_bytes(b'previous')
        with patch.object(staging.os, 'replace', side_effect=OSError(errno.EXDEV, 'cross-device')), \
                patch.object(staging.os, 'fsync', side_effect=OSError(errno.EIO, 'flush')):
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.EIO)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(self.source.read_bytes(), b'complete')
        self.assertEqual(list(self.root.glob('*.partial')), [])

    def test_published_copy_survives_locked_staging_leftover(self):
        self.source.write_bytes(b'complete')
        replace, unlink = staging.os.replace, staging.os.unlink
        def move(source, target):
            if Path(source).name == self.source.name:  # long_path may add a prefix
                raise OSError(errno.EXDEV, 'cross-device')
            replace(source, target)
        def remove(path):
            if Path(path).name == self.source.name:
                raise PermissionError(errno.EACCES, 'locked')
            unlink(path)
        with patch.object(staging.os, 'replace', side_effect=move), \
                patch.object(staging.os, 'unlink', side_effect=remove):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')
        self.assertEqual(self.source.read_bytes(), b'complete')

    def test_windows_cross_volume_error_uses_copy(self):
        self.source.write_bytes(b'complete')
        error = OSError(errno.EACCES, 'different volume')
        error.winerror = 17
        replace = staging.os.replace
        def move(source, target):
            if Path(source).name == self.source.name:  # long_path may add a prefix
                raise error
            replace(source, target)
        with patch.object(staging.os, 'replace', side_effect=move):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'complete')
        self.assertFalse(self.source.exists())

    def test_permanent_publication_lock_preserves_both_files(self):
        self.source.write_bytes(b'complete')
        self.target.write_bytes(b'previous')
        with patch.object(staging.os, 'replace', side_effect=PermissionError(errno.EACCES, 'locked')) as move, \
                patch.object(staging.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                self.stage.place(self.source, self.target)
        self.assertEqual(move.call_count, 6)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],
                         [0.05 * n for n in range(1, 6)])
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(self.source.read_bytes(), b'complete')

    def test_ambiguous_alternates_never_replace_previous_export(self):
        self.target.write_bytes(b'previous')
        alternatives = [self.source.with_name(self.source.stem + suffix)
                        for suffix in ('_1.f3d', '_2.f3d')]
        for path in alternatives:
            path.write_bytes(b'other')
        with patch.object(staging.time, 'sleep'), self.assertRaises(OSError):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertTrue(all(path.read_bytes() == b'other' for path in alternatives))

    def test_unrelated_output_never_replaces_previous_export(self):
        other = self.source.parent / 'unrelated.f3d'
        other.write_bytes(b'other')
        self.target.write_bytes(b'previous')
        with patch.object(staging.time, 'sleep'), self.assertRaises(OSError):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(other.read_bytes(), b'other')

    def test_read_io_error_propagates_without_retry(self):
        self.source.write_bytes(b'complete')
        self.target.write_bytes(b'previous')
        with patch('builtins.open', side_effect=OSError(errno.EIO, 'read')), \
                patch.object(staging.time, 'sleep') as sleep:
            with self.assertRaises(OSError) as raised:
                self.stage.place(self.source, self.target)
        self.assertEqual(raised.exception.errno, errno.EIO)
        sleep.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(self.source.read_bytes(), b'complete')

    def test_empty_output_preserves_previous_export(self):
        self.source.touch()
        self.target.write_bytes(b'previous')
        with patch.object(staging.time, 'sleep'), self.assertRaises(OSError):
            self.stage.place(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertTrue(self.source.exists())

    def test_partial_from_another_run_is_never_removed(self):
        other = self.root / 'other.partial'
        other.write_bytes(b'other run')
        self.source.write_bytes(b'complete')
        with patch.object(staging.os, 'replace', side_effect=OSError(errno.EXDEV, 'cross-device')), \
                patch.object(staging.shutil, 'copyfile', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(OSError):
                self.stage.place(self.source, self.target)
        self.assertEqual(other.read_bytes(), b'other run')
        self.assertEqual(self.source.read_bytes(), b'complete')
