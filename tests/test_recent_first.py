"""Newest designs first: everything is listed, then the designs changed most recently come first."""
import importlib.util
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests import test_autorun  # the module: importing its class would run its tests here too

from fusion_bulk_export import core, jobs
from fusion_bulk_export.autorun import check_settings, run_autorun
from fusion_bulk_export.command import bar, describe
from fusion_bulk_export.core import Exporter, Selection
from fusion_bulk_export.fusion import FusionAdapter

DAY = 86400
BASE = 1700000000


def file(identity, day=0, extension='f3d', **options):
    result = fake.File(identity.upper(), identity, extension=extension, **options)
    result.dateModified = BASE + day * DAY
    return result


class Undated(fake.File):
    """A design whose date Fusion raises on."""
    def __getattribute__(self, name):
        if name == 'dateModified':
            raise RuntimeError('3 : no date')
        return super().__getattribute__(name)


def account(*hubs):
    """hubs: lists of projects, each a list of files or (files, folders)."""
    made = []
    for h, projects in enumerate(hubs, 1):
        views = []
        for p, content in enumerate(projects, 1):
            files, folders = content if isinstance(content, tuple) else (content, ())
            views.append(NS(id='p%d%d' % (h, p), name='Project %d%d' % (h, p),
                            rootFolder=fake.folder(files=files, folders=folders)))
        made.append(NS(id='h%d' % h, name='Hub %d' % h, dataProjects=fake.Collection(*views)))
    return NS(dataHubs=fake.Collection(*made))


class RecentFirstTests(unittest.TestCase):
    def setUp(self):
        test_autorun.AutorunTests.setUp(self)

    def export(self, data, recent=True, electronics=False, **options):
        self.states = []
        exporter = Exporter(self.output, FusionAdapter(self.app))
        exporter.recent_first = recent
        exporter.electronics = electronics
        counts = exporter.run(data, progress=self.states.append, **options)
        self.seen = [state['id'] for state in self.states if state['phase'] == 'design']
        return exporter, counts

    def test_order_across_folders_projects_and_hubs(self):
        inner = fake.folder('Inner', [file('c', 9), file('note', 99, 'pdf')])
        data = account([([file('a', 1), file('b', 5)], [inner]), [file('d', 7)]], [[file('e', 8), file('f', 2)]])
        exporter, counts = self.export(data)
        self.assertEqual(self.seen, ['c', 'e', 'd', 'b', 'f', 'a', 'note'])
        self.assertEqual((counts['exported'], counts['files']), (6, 1))
        self.assertTrue(exporter.run_info['recent_first'])
        paths = {entry['id']: entry['files'][0]['path'] for entry in exporter.manifest['entries']}
        self.assertTrue(paths['c'].startswith('Hub 1/Project 11/Inner/'))
        self.assertTrue(paths['e'].startswith('Hub 2/Project 21/'))

    def test_off_keeps_the_folder_order(self):
        exporter, _ = self.export(account([[file('a', 1), file('b', 5)], [file('c', 9)]]), recent=False)
        self.assertEqual(self.seen, ['a', 'b', 'c'])
        self.assertNotIn('recent_first', exporter.run_info)

    def test_equal_and_unreadable_dates_keep_the_folder_order(self):
        missing = file('missing')
        missing.dateModified = None
        data = account([[Undated('U', 'u'), file('a', 3), missing, file('b', 3)], [file('c', 3), file('d', 4)]])
        _, counts = self.export(data)
        self.assertEqual(self.seen, ['d', 'a', 'b', 'c', 'u', 'missing'])
        self.assertEqual(counts['exported'], 6)

    def test_a_date_ahead_of_this_computers_clock_is_the_newest(self):
        ahead = file('ahead')
        ahead.dateModified = time.time() + 3 * DAY
        self.export(account([[file('old', -300), ahead, file('b', 1)]]))
        self.assertEqual(self.seen, ['ahead', 'b', 'old'])

    def test_an_item_that_cannot_be_read_is_left_out_by_itself(self):
        class Unreadable(fake.File):
            good_reads = 0

            def __getattribute__(self, name):
                if name == 'versionNumber':
                    self.good_reads -= 1
                    if self.good_reads < 0:
                        raise RuntimeError('3 : unreadable')
                return super().__getattribute__(name)
        for good_reads in (0, 1, 2):  # not when its folder is listed, when it is put in order, or when its turn comes
            with self.subTest(good_reads=good_reads):
                bad = Unreadable('X', 'x')
                bad.good_reads = good_reads
                self.export(account([[file('a', 1), bad, file('b', 2)], [file('c', 3)]]))
                manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
                self.assertEqual({(e['id'], e['status']) for e in manifest['entries']},
                                 {('a', 'done'), ('b', 'done'), ('c', 'done')})
                run = manifest['runs'][-1]
                self.assertEqual([(p['path'], p['items']) for p in run['discovery_errors']], [(['Hub 1', 'Project 11'], 1)])
                self.assertNotIn('error', run)

    def test_a_listing_that_ends_early_does_not_keep_the_listed_ones_from_being_saved(self):
        class Fatal(fake.File):
            def __getattribute__(self, name):
                if name in ('versionNumber', 'name'):
                    raise MemoryError('no memory')  # a problem of the run, not of the item
                return super().__getattribute__(name)
        data = account([[file('a', 1), file('b', 2)], [Fatal('X', 'x')]])
        with self.assertRaisesRegex(MemoryError, 'no memory'):
            self.export(data)
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual([(e['id'], e['status']) for e in manifest['entries']], [('b', 'done'), ('a', 'done')])
        self.assertIn('no memory', manifest['runs'][-1]['error'])

    def test_drawings_and_electronics_still_come_last(self):
        data = account([[file('sheet', 9, 'f2d'), file('board', 9, 'fbrd'), file('note', 9, 'pdf'), file('a', 1)]])
        self.export(data, electronics=True)
        self.assertEqual(self.seen, ['a', 'note', 'sheet', 'board'])

    def test_linked_designs_keep_their_place(self):
        assembly = file('assembly', 9, references=1)
        part = assembly.childReferences.item(0)
        part.dateModified = BASE
        self.export(account([[part, file('other', 5), assembly]]))
        self.assertEqual(self.seen, ['assembly', 'other', part.id])

    def test_cancel_while_listing_exports_nothing(self):
        data = account([[file('a', 1), file('b', 2)], [file('c', 3)]])
        listed = []

        def cancelled():
            return len(listed) >= 2
        exporter = Exporter(self.output, FusionAdapter(self.app))
        exporter.recent_first = True
        original = exporter.item_kind

        def item_kind(item):
            if item.id not in listed:
                listed.append(item.id)
            return original(item)
        exporter.item_kind = item_kind
        exporter.prepare_names = lambda *args: None  # it asks for each kind before the item is listed
        counts = exporter.run(data, cancelled)
        self.assertEqual(listed, ['a', 'b'])  # the next project is not listed
        self.assertEqual(counts['exported'], 0)
        self.assertEqual(exporter.manifest['entries'], [])
        self.assertTrue(exporter.run_info['canceled'] and exporter.run_info['cancelled'])
        self.export(data)
        self.assertEqual(self.seen, ['c', 'b', 'a'])

    def test_resume_keeps_the_order_and_skips_what_is_done(self):
        files = [file('a', 1), file('b', 5), file('c', 3), file('d', 4)]
        exporter = Exporter(self.output, FusionAdapter(self.app))
        exporter.recent_first = True
        counts = exporter.run(account([files]), lambda: files[3].calls > 0)
        self.assertTrue(exporter.run_info['canceled'])
        self.assertEqual((files[1].calls > 0, files[2].calls, files[0].calls), (True, 0, 0))
        done = counts['exported']
        before = files[1].calls
        _, counts = self.export(account([files]))
        self.assertEqual(self.seen, ['b', 'd', 'c', 'a'])
        self.assertEqual(files[1].calls, before)
        self.assertEqual((counts['up_to_date'], counts['exported']), (done, 4 - done))

    def test_a_failed_design_keeps_its_place_on_the_next_run(self):
        new, old = file('new', 9), file('old', 1)
        new.failures = 9
        _, counts = self.export(account([[old, new]]))
        self.assertEqual(counts['failed'], 1)
        new.failures = 0
        self.export(account([[old, new]]))
        self.assertEqual(self.seen, ['new', 'old'])

    def test_limit_takes_the_most_recent_not_yet_exported(self):
        files = [file('a', 1), file('note', 9, 'pdf'), file('b', 5), file('c', 3), file('d', 4)]
        exporter, counts = self.export(account([files]), limit=2)
        self.assertEqual(self.seen, ['b', 'd'])
        self.assertEqual((counts['exported'], counts['files']), (2, 0))
        self.assertTrue(exporter.run_info['limit_reached'])
        self.export(account([files]), limit=1)
        self.assertEqual(self.seen, ['b', 'd', 'c'])
        exporter, counts = self.export(account([files]), limit=5)
        self.assertEqual(self.seen, ['b', 'd', 'c', 'a', 'note'])
        self.assertEqual((counts['exported'], counts['files']), (1, 1))
        self.assertNotIn('limit_reached', exporter.run_info)

    def test_a_folder_that_cannot_be_listed_is_reported_and_the_rest_goes_on(self):
        broken = fake.folder('Broken')
        broken.dataFiles = NS(count=1, item=lambda index: 1 / 0)
        exporter, counts = self.export(account([([file('a', 1)], [broken]), [file('b', 2)]]))
        self.assertEqual(self.seen, ['b', 'a'])
        self.assertEqual(len(exporter.run_info['discovery_errors']), 1)
        self.assertEqual(counts['exported'], 2)

    def test_selection_is_kept(self):
        data = account([[file('a', 1)], [file('b', 2)]], [[file('c', 3)]])
        self.export(data, selection=Selection({'p11': None, 'p21': None}))
        self.assertEqual(self.seen, ['c', 'a'])

    def test_progress_while_listing_and_exporting(self):
        with patch.object(core, 'LISTING_REPORT_SECONDS', 0):
            self.export(account([[file('a', 1), file('note', 1, 'pdf')], [file('b', 2)]]))
        listing = [state for state in self.states if state['phase'] == 'listing']
        self.assertEqual([state['design'] for state in listing], [0, 1, 2, 2, 3, 3])
        self.assertIn('3 items so far\nThe export starts once everything is listed.', describe(listing[-1]))
        items = [state for state in self.states if state['phase'] == 'design']
        self.assertTrue(describe(items[0]).startswith('Newest first, design 1 of 2: B\n'))
        self.assertTrue(describe(items[2]).startswith('File 3 of 3: NOTE\n'))
        self.assertEqual([bar(state) for state in items], [(3, 0), (3, 1), (3, 2)])

    def test_job_lists_first_and_stop_works_while_listing(self):
        self.app.data = account([[file('a', 1), file('b', 5)]], [[file('c', 9)]])
        config = self.root / 'autorun.json'
        config.write_text(json.dumps(dict(output=str(self.output), recent_first=True)))
        result = run_autorun(self.app, config)
        self.assertIs(result['recent_first'], True)
        self.assertEqual(result['counts']['exported'], 3)
        log = (self.output / 'autorun.log').read_text(encoding='utf-8')
        self.assertIn('listing project 1/2: 0 items', log)
        (self.output / 'STOP').write_text('')
        config.write_text(json.dumps(dict(output=str(self.output), recent_first=True)))
        result = run_autorun(self.app, config)
        self.assertEqual((result['canceled'], result['found']), (True, 0))


class RecentFirstSettingsTests(unittest.TestCase):
    def test_job_setting(self):
        self.assertIs(check_settings({})[1].recent_first, False)
        self.assertIs(check_settings(dict(recent_first=True))[1].recent_first, True)
        with self.assertRaisesRegex(ValueError, 'recent_first must be true or false'):
            check_settings(dict(recent_first=1))

    def test_protocol_field(self):
        self.assertIn('recent_first', jobs.FEATURES)
        job = dict(protocol=1, id='j', requested='2026-01-01T00:00:00Z', output_dir=str(Path.cwd()), recent_first=True)
        self.assertIs(jobs.validate(job, 'j').config['recent_first'], True)

    def test_command_line_flag_reaches_the_job(self):
        spec = importlib.util.spec_from_file_location(
            'autorun_launcher_recent', Path(__file__).parent.parent / 'scripts' / 'autorun.py')
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as temp:
            installed = Path(temp) / 'AddIns' / 'FusionBulkExport'
            installed.mkdir(parents=True)
            for wanted in (True, False):
                launcher.install(installed, Path(temp) / 'out', 'export', recent_first=wanted)
                config = json.loads((installed / 'autorun.json').read_text(encoding='utf-8'))
                self.assertEqual(config.get('recent_first', False), wanted)


if __name__ == '__main__':
    unittest.main()
