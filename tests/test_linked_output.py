"""Exercise output operations through a second spelling of the same folder."""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
from tests import test_f3z, test_older_versions
from fusion_bulk_export import checks, core
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter


class LinkedOutputTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        real = self.base / 'real'
        real.mkdir()
        self.root = self.base / 'mapped'
        try:
            self.root.symlink_to(real, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('symbolic links unavailable')
        self.adapter = FusionAdapter(NS(documents=fake.Documents()))

    def test_partial_retry_reuses_archive_then_rerun_is_up_to_date(self):
        file = fake.File()
        data = fake.data([file])
        execute = fake.Manager.execute
        def no_step(manager, path):
            return False if path.endswith('.step') else execute(manager, path)
        with patch.object(fake.Manager, 'execute', no_step):
            exporter = Exporter(self.root, self.adapter)
            exporter.run(data)
        entry = exporter.manifest['entries'][0]
        self.assertEqual([info['role'] for info in entry['files']], ['archive'])
        archive = self.root / entry['files'][0]['path']
        before = archive.stat()
        written = []
        def record(manager, path):
            written.append(Path(path).suffix)
            return execute(manager, path)
        with patch.object(fake.Manager, 'execute', record):
            exporter = Exporter(self.root, self.adapter)
            counts = exporter.run(data)
        self.assertEqual(counts['exported'], 1)
        self.assertNotIn('.f3d', written)
        self.assertEqual((archive.stat().st_ino, archive.stat().st_mtime_ns),
                         (before.st_ino, before.st_mtime_ns))
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)
        written.clear()
        with patch.object(fake.Manager, 'execute', record):
            Exporter(self.root, self.adapter).run(data)
        self.assertEqual(written, [])

    def run_linked_case(self, case_type, method):
        # Reuse detailed workflow assertions, but keep the chosen root unresolved.
        case = case_type(method)
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.root = self.root
        if hasattr(case, 'folder'):
            case.folder = test_f3z.Folder(self.root)
        getattr(case, method)()

    def test_bundle_and_check(self):
        self.run_linked_case(test_f3z.LauncherTests, 'test_bundle_subcommand_then_check')

    def test_export_assembly_and_report_links(self):
        self.run_linked_case(test_f3z.ExportTests, 'test_option_on_and_off')

    def test_move_older_versions_and_check(self):
        self.run_linked_case(test_older_versions.OlderVersionsTests,
                             'test_by_default_a_new_version_moves_the_older_versions_files_to_older_versions')

    def test_partial_retry_does_not_reuse_a_file_outside_root(self):
        outside = self.base / 'outside'
        outside.mkdir()
        saved = outside / 'saved.f3d'
        saved.write_bytes(b'saved')
        (self.root / 'escape').symlink_to(outside, target_is_directory=True)
        info = core.file_info(self.root / 'escape/saved.f3d', self.root)
        exporter = Exporter(self.root, self.adapter)
        for relative in ('escape/saved.f3d', '../outside/saved.f3d', str(saved)):
            with self.subTest(path_kind=('absolute' if Path(relative).is_absolute() else 'relative')):
                record = dict(info, path=relative)
                with patch.object(self.adapter, 'export', return_value=[]):
                    kept = exporter.export_checked(fake.File(), self.root / 'new', {'files': [record]})
                self.assertEqual(kept, [])
                self.assertIsNotNone(exporter.removable(record, set())[1])
        self.assertEqual(saved.read_bytes(), b'saved')


if __name__ == '__main__':
    unittest.main()
