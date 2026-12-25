"""Readable files use the ordinary optional-file lifecycle."""
import errno
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import core, fusion, readable


class DetailsFilesTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.file = fake.File('Part', 'part')
        self.adapter = fusion.FusionAdapter(NS(documents=fake.Documents()))

    def export(self, details):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.run(fake.data([self.file]), details=details)
        entries = json.loads((self.root / 'manifest.json').read_text())['entries']
        return exporter, max(entries, key=lambda entry: entry['version'])

    def test_off_on_resume_and_repair(self):
        _, entry = self.export(False)
        self.assertNotIn('details_json', {info['role'] for info in entry['files']})
        _, entry = self.export(True)
        files = {info['role']: info for info in entry['files']}
        self.assertIn('details_json', files)
        self.assertIn('details_html', files)
        exporter, _ = self.export(True)
        self.assertEqual(exporter.run_info['counts']['up_to_date'], 1)
        path = self.root / files['details_json']['path']
        path.write_text('damaged')
        exporter, _ = self.export(True)
        self.assertEqual(exporter.run_info['counts']['exported'], 1)

    def test_older_versions(self):
        self.export(True)
        self.file.versionNumber += 1
        self.export(True)
        self.assertEqual(len(list((self.root / 'Older versions').rglob('*.details.json'))), 1)
        self.assertEqual(len(list((self.root / 'Older versions').rglob('*.details.html'))), 1)

    def test_check_damaged_and_missing_details(self):
        from scripts import autorun
        import contextlib
        import io
        _, entry = self.export(True)
        info = next(info for info in entry['files'] if info['role'] == 'details_json')
        path = self.root / info['path']
        path.write_text('damaged')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(autorun.check(self.root), 1)
        self.export(True)
        path.rename(path.with_name(path.name + '.away'))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(autorun.check(self.root), 1)

    def saved(self):
        return sorted(path.name for path in self.root.rglob('Part*'))

    def test_canceled_while_reading_leaves_no_file_of_the_design(self):
        stop = [False]

        def write(design, path, title, cancel):
            stop[0] = True
            cancel()
        exporter = core.Exporter(self.root, self.adapter)
        with mock.patch.object(readable, 'write', write):
            exporter.run(fake.data([self.file]), cancelled=lambda: stop[0], details=True)
        self.assertEqual(self.saved(), [])
        _, entry = self.export(True)
        self.assertEqual(entry['status'], 'done')

    def test_an_error_costs_only_the_details_and_is_tried_again(self):
        with mock.patch.object(readable, 'write', side_effect=ValueError('private name')):
            _, entry = self.export(True)
        self.assertEqual(entry['status'], 'done')
        self.assertEqual({info['role'] for info in entry['files']}, {'archive', 'step'})
        self.assertEqual(set(entry['format_errors']), {'details_json', 'details_html'})
        self.assertNotIn('private', json.dumps(entry['format_errors']))
        _, entry = self.export(True)
        self.assertIn('details_html', {info['role'] for info in entry['files']})
        self.assertFalse(entry.get('format_errors'))

    def test_a_full_disk_is_not_taken_for_a_missing_page(self):
        with mock.patch.object(readable, 'write', side_effect=OSError(errno.ENOSPC, 'No space left on device')):
            exporter = core.Exporter(self.root, self.adapter)
            try:
                exporter.run(fake.data([self.file]), details=True)
            except Exception as error:
                self.assertTrue(core.disk_full(error) or isinstance(error, core.Trouble), error)
        done = [entry for entry in json.loads((self.root / 'manifest.json').read_text())['entries']
                if entry.get('status') == 'done']
        self.assertEqual(done, [])


if __name__ == '__main__':
    unittest.main()
