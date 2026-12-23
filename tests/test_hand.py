from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import checks, core, fusion, hand, names, report

PAGE = names.HAND_PAGE
URL = 'https://example.autodesk360.com/g/item?a=1&b=2'


class HandTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = NS(documents=fake.Documents())
        self.adapter = fusion.FusionAdapter(self.app)
        self.adapter.staging = core.Staging(self.root)

    def export(self, files):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.run(fake.data(files))
        report.write(exporter)
        return exporter

    def drawing(self, name='Sheet', identity='drawing-1', version=3):
        return fake.File(name, identity, version, extension='f2d')

    def rows(self, exporter):
        return hand.items(exporter.manifest, self.root)

    def save(self, row, ending='.pdf', version=None):
        stem = row['file'] if version is None else '%s v%d' % (row['file'].rsplit(' v', 1)[0], version)
        path = self.root / row['folder'] / (stem + ending)
        path.write_bytes(b'saved by the person')
        return path

    def test_lists_without_opening_and_links_only_what_fusion_gave(self):
        linked, plain = self.drawing(), self.drawing('Other', 'drawing-2')
        linked.fusionWebURL = URL
        exporter = self.export([linked, plain])
        self.assertEqual(linked.calls + plain.calls, 0)
        rows = {row['name']: row for row in self.rows(exporter)}
        self.assertEqual(rows['Sheet']['url'], URL)
        self.assertIsNone(rows['Other']['url'])
        self.assertEqual(rows['Sheet']['file'], 'Sheet v3')
        self.assertTrue((self.root / rows['Sheet']['folder']).is_dir())
        page = (self.root / PAGE).read_text(encoding='utf-8')
        self.assertIn('0 of 2 drawings saved by hand.', page)
        self.assertEqual(page.count('>Open</a>'), 1)
        self.assertIn('a=1&amp;b=2', page)
        self.assertIn(names.HAND_FOLDER, page)
        self.assertIn('href="Drawings%20to%20save%20by%20hand.html"',
                      (self.root / 'index.html').read_text(encoding='utf-8'))

    def test_saved_file_counts_and_a_newer_version_is_changed_since(self):
        first, second = self.drawing(), self.drawing('Other', 'drawing-2')
        exporter = self.export([first, second])
        row = next(row for row in self.rows(exporter) if row['name'] == 'Sheet')
        mine = self.save(row, '.PDF')
        before = mine.stat().st_mtime_ns
        exporter = self.export([first, second])
        notes = report.summary(exporter.run_info['counts'], exporter.run_info, exporter.manifest, self.root)['notes']
        self.assertTrue(any(note.startswith('1 of 2 drawings saved by hand.') for note in notes))
        self.assertIn('Saved (v3)', (self.root / PAGE).read_text(encoding='utf-8'))
        first.versionNumber = 4
        exporter = self.export([first, second])
        row = next(row for row in self.rows(exporter) if row['name'] == 'Sheet')
        self.assertEqual((row['status'], row['saved_version'], row['file']), ('changed', 3, 'Sheet v4'))
        self.assertIn('0 of 2 drawings saved by hand; 1 changed since.', (self.root / PAGE).read_text(encoding='utf-8'))
        self.assertEqual((mine.read_bytes(), mine.stat().st_mtime_ns), (b'saved by the person', before))
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)

    def test_empty_wrong_type_and_unversioned_files_do_not_count(self):
        exporter = self.export([self.drawing()])
        row = self.rows(exporter)[0]
        self.save(row, '.txt')
        (self.root / row['folder'] / 'Sheet.pdf').write_bytes(b'x')
        (self.root / row['folder'] / 'Sheet v3.dwg').write_bytes(b'')
        self.assertEqual(self.rows(exporter)[0]['status'], 'todo')

    def test_same_names_stay_apart_and_what_was_saved_keeps_counting(self):
        first = self.drawing()
        exporter = self.export([first])
        self.save(self.rows(exporter)[0])
        exporter = self.export([first, self.drawing(identity='drawing-2')])
        rows = self.rows(exporter)
        self.assertEqual(sorted(row['status'] for row in rows), ['done', 'todo'])
        self.assertEqual(len({row['file'] for row in rows}), 2)

    def test_a_renamed_drawing_keeps_what_was_saved(self):
        first = self.drawing()
        exporter = self.export([first])
        self.save(self.rows(exporter)[0])
        first.name = 'New name'
        exporter = self.export([first])
        row = self.rows(exporter)[0]
        self.assertEqual((row['status'], row['file']), ('done', 'New name v3'))

    def test_a_drawing_renamed_to_the_name_of_another_does_not_take_its_file(self):
        first, second = self.drawing('Old', 'drawing-1'), self.drawing('Sheet', 'drawing-2')
        first.versionNumber = 5  # tells the two apart below
        exporter = self.export([first, second])
        self.save(next(row for row in self.rows(exporter) if row['name'] == 'Sheet'))
        first.name = 'Sheet'
        for _ in range(2):  # and it stays so
            exporter = self.export([first, second])
            rows = {row['file']: row['status'] for row in self.rows(exporter)}
            self.assertEqual(rows['Sheet v3'], 'done')
            self.assertEqual(sorted(rows.values()), ['done', 'todo'])
            self.assertNotIn('Sheet v5', rows)
        # The one that had the name first keeps it, also when it comes later in the manifest.
        exporter.manifest['entries'].reverse()
        self.assertEqual({row['file']: row['status'] for row in self.rows(exporter)}['Sheet v3'], 'done')

    def test_names_are_escaped_and_made_safe(self):
        exporter = self.export([self.drawing('<img src=x>/"a"')])
        page = (self.root / PAGE).read_text(encoding='utf-8')
        self.assertNotIn('<img', page)
        self.assertNotIn('/', self.rows(exporter)[0]['file'])

    def test_electronics_with_the_option_off_is_listed_apart(self):
        board = fake.File('Lamp', 'board-1', extension='fbrd')
        schematic = fake.File('Lamp', 'schematic-1', extension='fsch')
        exporter = self.export([board, schematic, self.drawing()])
        rows = self.rows(exporter)
        self.assertEqual({row['file'] for row in rows}, {'Lamp board v3', 'Lamp schematic v3', 'Sheet v3'})
        self.save(next(row for row in rows if row['type'] == 'fbrd'), '.brd')
        lines = hand.count_lines(hand.counts(self.rows(exporter)))
        self.assertEqual(lines, ['0 of 1 drawing saved by hand.', '1 of 2 electronics files saved by hand.'])

    def test_a_drawing_the_export_saved_is_not_listed(self):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        with patch.object(fusion.adsk, 'doEvents', fake.do_events), \
                patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0):
            exporter.run(fake.data([self.drawing()]))
        report.write(exporter)
        self.assertEqual(self.rows(exporter), [])
        self.assertFalse((self.root / PAGE).exists())
        self.assertFalse((self.root / 'Saved by hand').exists())

    def test_a_manifest_without_the_new_field_is_read(self):
        manifest = {'entries': [
            {'kind': 'drawing', 'id': 'a', 'version': 1, 'hub': 'H', 'project': 'P', 'path': [],
             'name': 'Old', 'status': 'skipped'},
            {'kind': 'file', 'id': 'b', 'version': 2, 'hub': 'H', 'project': 'P', 'path': ['F'],
             'name': 'Board', 'status': 'unsupported', 'error': core.native_reason('fbrd')}]}
        self.assertEqual([row['file'] for row in hand.items(manifest, self.root)], ['Old v1', 'Board board v2'])

    def test_status_counts_without_names(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'autorun_script', Path(__file__).resolve().parent.parent / 'scripts' / 'autorun.py')
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        self.export([self.drawing('Private name')])
        facts = {}
        lines = script.summary(self.root, facts)
        self.assertEqual(facts['saved_by_hand'], {'drawing': {'total': 1, 'saved': 0, 'changed': 0}})
        self.assertIn('0 of 1 drawing saved by hand.', lines)
        self.assertNotIn('Private name', str(lines))


if __name__ == '__main__':
    unittest.main()
