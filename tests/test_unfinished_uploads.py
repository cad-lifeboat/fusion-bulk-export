"""Designs Fusion is still uploading: DataFile.id is a path in Fusion's local cache (with the
person's user name) until the upload is done, and the lasting cloud id after that."""
import contextlib
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests import test_assemblies, test_autorun
from tests.test_assemblies import launcher
from tests.test_manifest_schema import validate
from tests.status_schema import validate as validate_status
from fusion_bulk_export import core, report
from fusion_bulk_export.autorun import design_list, inventory
from fusion_bulk_export.command import describe
from fusion_bulk_export.core import Exporter, Selection, is_unfinished_upload
from fusion_bulk_export.jobs import Service

DOCS = Path(__file__).resolve().parents[1] / 'docs'
LOCAL = 'C:/Users/Synthetic Person/AppData/Local/Autodesk/cache/_Part.0f1e.f3d'
OTHER = LOCAL.replace('0f1e', '2d3c').replace('/', '\\')
URN = 'urn:adsk.wipprod:dm.lineage:part'
LINE = '%s still being uploaded by Fusion and %s left out. Run the export again when Fusion has finished.'
ONE, TWO = LINE % ('1 design was', 'was'), LINE % ('2 designs were', 'were')


class CoreTime:
    """The time module as core.py sees it; the clocks of other modules and threads stay real."""
    def __init__(self, **changed):
        self.__dict__.update(changed)

    def __getattr__(self, name):
        return getattr(time, name)


class UploadTests(unittest.TestCase):
    run_export = test_assemblies.ExportTests.run_export
    entries = test_assemblies.ExportTests.entries
    linked = test_assemblies.ExportTests.linked
    archive_path = test_assemblies.ExportTests.archive_path

    def setUp(self):
        test_assemblies.ExportTests.setUp(self)
        self.slept = 0
        self.steps = []  # (seconds slept, what happens then)

        def sleep(seconds):
            self.slept += seconds
            while self.steps and self.slept >= self.steps[0][0]:
                self.steps.pop(0)[1]()
        self.time = CoreTime(sleep=sleep)
        pause = patch.object(core, 'time', self.time)
        pause.start()
        self.addCleanup(pause.stop)

    def finish(self, file, after, identity=URN):
        self.steps.append((after, lambda: setattr(file, 'id', identity)))

    def assert_no_path(self):
        for path in self.root.rglob('*'):
            self.assertNotIn('0f1e', path.name)
            if path.is_file():
                self.assertNotIn(b'Synthetic Person', path.read_bytes(), path.name)

    def test_recognized_by_its_path(self):
        for identity in (LOCAL, OTHER, '/Users/someone/Library/x.f3d'):
            self.assertTrue(is_unfinished_upload(identity))
        for identity in (URN, 'urn:adsk:x/y', 'part', 'a.b-c_d', '', None):
            self.assertFalse(is_unfinished_upload(identity))

    def test_waits_for_the_lasting_id(self):
        file = fake.File('Part', LOCAL)
        self.finish(file, 12)
        exporter, counts = self.run_export(fake.data([file, fake.File('B', 'b')]))
        self.assertEqual(self.slept, 15)
        self.assertEqual(set(self.entries(exporter)), {URN, 'b'})
        self.assertEqual(counts['exported'], 2)
        self.assertNotIn('unfinished_uploads', exporter.run_info)
        self.assert_no_path()
        exporter, counts = self.run_export(fake.data([file, fake.File('B', 'b')]))
        self.assertEqual((counts['exported'], counts['up_to_date'], len(exporter.manifest['entries'])), (0, 2, 2))

    def test_waits_a_minute_in_the_whole_run_then_leaves_them_out(self):
        folders = [fake.folder('F1', [fake.File('Part', LOCAL), fake.File('A', 'a')]),
                   fake.folder('F2', [fake.File('Other', OTHER), fake.File('B', 'b')])]
        exporter, counts = self.run_export(fake.data(folders=folders))
        self.assertEqual(self.slept, core.UPLOAD_WAIT_SECONDS)
        self.assertEqual(set(self.entries(exporter)), {'a', 'b'})
        self.assertEqual((counts['exported'], exporter.run_info['found']), (2, 2))
        self.assertEqual(exporter.run_info['unfinished_uploads'], 2)
        self.assertFalse(exporter.run_info['canceled'])
        page, _ = report.write(exporter, counts)
        self.assertEqual(page.read_text(encoding='utf-8').count(TWO), 1)
        self.assertEqual(report.summary(counts, exporter.run_info, exporter.manifest, '/o')['notes'].count(TWO), 1)
        facts = {}
        self.assertEqual('\n'.join(launcher.summary(self.root, facts)).count(TWO), 1)
        self.assertEqual(facts['unfinished_uploads'], 2)
        validate_status(facts)
        schema = json.loads((DOCS / 'manifest-schema.json').read_text(encoding='utf-8'))
        validate(json.loads((self.root / 'manifest.json').read_text(encoding='utf-8')), schema, schema)
        self.assert_no_path()

    def test_time_fusion_takes_to_list_counts_too(self):
        folder = fake.folder('F', [fake.File('Part', LOCAL)])
        now = [0.0]

        class Slow(fake.Collection):
            def item(self, index):
                now[0] += 20
                return super().item(index)
        folder.dataFiles = Slow(*folder.dataFiles.items)
        self.time.monotonic = lambda: now[0]
        exporter, _ = self.run_export(fake.data(folders=[folder]))
        self.assertEqual(self.slept, 15)  # 25 seconds a round
        self.assertEqual(exporter.run_info['unfinished_uploads'], 1)

    def test_a_listing_that_fails_meanwhile_is_asked_again(self):
        file = fake.File('Part', LOCAL)
        folder = fake.folder('F', [file, fake.File('B', 'b')])
        good = folder.dataFiles

        class Failing(fake.Collection):
            def item(self, index):
                raise RuntimeError('2 : InternalValidationError : dataFile')
        self.steps.append((4, lambda: setattr(folder, 'dataFiles', Failing(1))))
        self.finish(file, 11)
        self.steps.append((12, lambda: setattr(folder, 'dataFiles', good)))
        exporter, _ = self.run_export(fake.data(folders=[folder]))
        self.assertEqual(self.slept, 15)
        self.assertEqual(set(self.entries(exporter)), {URN, 'b'})
        self.assertEqual(exporter.run_info['discovery_errors'], [])

    def test_stop_works_while_waiting(self):
        folders = [fake.folder('F1', [fake.File('Part', LOCAL)]), fake.folder('F2', [fake.File('B', 'b')])]
        for account in (fake.data(folders=folders), fake.data(folders=folders[:1])):
            self.slept = 0
            exporter, counts = self.run_export(account, cancelled=lambda: self.slept >= 2)
            self.assertEqual(self.slept, 2)
            self.assertTrue(exporter.run_info['canceled'])
            self.assertEqual(counts['exported'], 0)

    def test_no_wait_without_an_upload_nor_after_the_limit(self):
        folders = [fake.folder('F1', [fake.File('A', 'a')]), fake.folder('F2', [fake.File('Part', LOCAL)])]
        exporter, _ = self.run_export(fake.data(folders=folders), limit=1)
        self.assertEqual(self.slept, 0)
        self.assertNotIn('unfinished_uploads', exporter.run_info)
        self.assertEqual(set(self.entries(exporter)), {'a'})

    def test_only_chosen_folders_are_waited_for(self):
        folders = [fake.folder('F1', [fake.File('A', 'a')]), fake.folder('F2', [fake.File('Part', LOCAL)])]
        self.run_export(fake.data(folders=folders), selection=Selection({'project-1': [['F1']]}))
        self.assertEqual(self.slept, 0)

    def test_progress_says_what_it_waits_for(self):
        texts = []
        self.run_export(fake.data([fake.File('Part', LOCAL)]), progress=lambda state: texts.append(describe(state)))
        self.assertEqual(sum('Waiting for Fusion to finish uploading 1 design.' in text for text in texts), 12)
        self.assertNotIn('Synthetic Person', ''.join(texts))

    def earlier(self, *files, **options):
        """A folder exported by an earlier version, which recorded local paths as ids."""
        with patch.object(core, 'is_unfinished_upload', lambda identity: False), \
                patch('fusion_bulk_export.fusion.is_unfinished_upload', lambda identity: False):
            return self.run_export(fake.data(files), **options)[0]

    def test_an_entry_recorded_under_a_path_is_taken_over(self):
        part = fake.File('Part', LOCAL)
        assembly = self.linked('assembly', part)
        before = self.earlier(part, assembly)
        path = self.archive_path(self.entries(before)[LOCAL])
        part.id = URN
        calls = part.calls
        exporter, counts = self.run_export(fake.data([part, assembly]))
        entries = self.entries(exporter)
        self.assertEqual((counts['exported'], counts['up_to_date']), (0, 2))
        self.assertEqual(set(entries), {URN, 'assembly'})
        self.assertEqual(self.archive_path(entries[URN]), path)
        self.assertEqual(json.loads(entries[URN]['key'])[2], URN)
        self.assertEqual((entries['assembly']['references'][0]['id'], entries['assembly']['references'][0]['path']),
                         (URN, path))
        self.assertEqual(part.calls, calls)
        self.assertNotIn('Synthetic Person', (self.root / 'manifest.json').read_text(encoding='utf-8'))
        # The next version keeps the name, and the older one is moved away as usual.
        part.versionNumber = part.latestVersionNumber = 4
        exporter, counts = self.run_export(fake.data([part, assembly]))
        self.assertEqual(counts['exported'], 1)
        self.assertEqual({Path(self.archive_path(e)).name for e in exporter.manifest['entries']
                          if e['id'] == URN and e['status'] == 'done'}, {'Part v4.f3d'})
        self.assertEqual(sorted(e['status'] for e in exporter.manifest['entries'] if e['id'] == URN), ['done', 'moved'])

    def test_a_crash_after_taking_over_leaves_one_entry(self):
        part = fake.File('Part', LOCAL)
        self.earlier(part)
        part.id = URN
        exporter = Exporter(self.root, self.adapter)
        with patch.object(exporter, 'export_one', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            exporter.run(fake.data([part]))
        exporter, counts = self.run_export(fake.data([part]))
        self.assertEqual((counts['exported'], len(exporter.manifest['entries'])), (0, 1))

    def test_not_taken_over_when_it_is_not_certain(self):
        def two_files(part):
            return [part, fake.File('Part', 'twin')]

        def newer(part):
            part.versionNumber = part.latestVersionNumber = 9
            return [part]

        def renamed(part):
            part.name = 'Another'
            return [part]
        for change in (two_files, newer, renamed):
            with self.subTest(change=change.__name__):
                test_assemblies.ExportTests.setUp(self)
                part = fake.File('Part', LOCAL)
                self.earlier(part)
                part.id = URN
                files = change(part)
                exporter, counts = self.run_export(fake.data(files))
                self.assertEqual(counts['exported'], len(files))
                self.assertIn(LOCAL, self.entries(exporter))
        test_assemblies.ExportTests.setUp(self)
        one, two = fake.File('Part', LOCAL), fake.File('Part', OTHER)
        self.earlier(one, two)
        one.id = URN
        _, counts = self.run_export(fake.data([one]))
        self.assertEqual(counts['exported'], 1)

    def test_a_link_to_an_unfinished_design_has_no_path(self):
        part = fake.File('Part', LOCAL)
        assembly = self.linked('assembly', part)
        exporter, _ = self.run_export(fake.data([assembly, part]), f3z_bundles=True)
        entry = self.entries(exporter)['assembly']
        self.assertEqual(entry['references'], [dict(id=None, name='Part', version=3, path=None)])
        self.assertIn('not in this export', entry['f3z_not_built'])
        self.assertNotIn('f3z', entry)
        schema = json.loads((DOCS / 'manifest-schema.json').read_text(encoding='utf-8'))
        validate(json.loads((self.root / 'manifest.json').read_text(encoding='utf-8')), schema, schema)
        report.write(exporter, {})
        self.assert_no_path()
        part.id = URN
        self.adapter.child_cache = {}  # a new run has a new adapter
        exporter, counts = self.run_export(fake.data([assembly, part]))
        self.assertEqual((counts['exported'], counts['up_to_date']), (1, 1))
        link = self.entries(exporter)['assembly']['references'][0]
        self.assertEqual((link['id'], link['path']), (URN, self.archive_path(self.entries(exporter)[URN])))

    def test_the_inventory_lists_and_counts_them_without_the_path(self):
        lines = []
        listing = inventory(fake.data([fake.File('Part', LOCAL), fake.File('B', 'b')]), NS(write=lines.append))
        files = listing['hubs']['hub-1']['projects']['project-1']['files']
        self.assertEqual([(f['id'], f['name'], f.get('unfinished_upload')) for f in files],
                         [(None, 'Part', True), ('b', 'B', None)])
        self.assertEqual((listing['counts']['designs'], listing['counts']['unfinished_uploads']), (2, 1))
        self.assertTrue(lines[-1].endswith(', 1 still being uploaded'), lines[-1])
        self.assertNotIn('Synthetic Person', json.dumps(listing) + ''.join(lines))
        schema = json.loads((DOCS / 'inventory-schema.json').read_text(encoding='utf-8'))
        validate(listing, schema, schema)

    def test_a_design_list_counts_linked_designs_still_uploading(self):
        part = fake.File('Part', LOCAL)
        assembly = self.linked('assembly', part)
        view, count = design_list(fake.with_parents(fake.data([assembly, part])), ['assembly'])
        self.assertEqual((count, view.unfinished_uploads), (1, 1))
        exporter, counts = self.run_export(view)
        self.assertEqual((counts['exported'], exporter.run_info['unfinished_uploads']), (1, 1))
        self.assert_no_path()

    def test_a_job_says_so(self):
        text = Service.done_message(dict(exported=1), dict(unfinished_uploads=1))
        self.assertEqual(text, 'Exported 1 design and 0 already up to date. ' + ONE)


class ResultTests(unittest.TestCase):
    run_with = test_autorun.AutorunTests.run_with

    def setUp(self):
        test_autorun.AutorunTests.setUp(self)
        pause = patch.object(core, 'time', CoreTime(sleep=lambda seconds: None))
        pause.start()
        self.addCleanup(pause.stop)

    def test_result_and_status(self):
        self.files[0].id = LOCAL
        result = self.run_with()
        self.assertEqual((result['unfinished_uploads'], result['counts']['exported']), (1, 2))
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(launcher.main(['status', str(self.output)]), 0)
        self.assertEqual(stream.getvalue().count(ONE), 1)
        for path in self.output.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'Synthetic Person', path.read_bytes(), path.name)


if __name__ == '__main__':
    unittest.main()
