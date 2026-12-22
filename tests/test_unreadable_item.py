"""One item Fusion cannot read is left out and reported; everything else is exported as before."""
from collections import Counter
import contextlib
import errno
import io
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake, test_assemblies
from tests.test_launcher import launcher
from fusion_bulk_export import autorun, core, report
from fusion_bulk_export.core import Selection

ERROR = '3 : the item cannot be read'
FACTS = ('name', 'id', 'versionNumber', 'fileExtension')


class Moody(fake.File):
    """A cloud file whose properties in bad raise, from read number after + 1 on."""
    bad, after, error, reads = (), 0, RuntimeError(ERROR), None

    def __getattribute__(self, name):
        get = super().__getattribute__
        if name in get('bad'):
            if get('reads') is None:
                self.reads = Counter()
            get('reads')[name] += 1
            if get('reads')[name] > get('after'):
                raise get('error')
        return get(name)


class BadPlace:
    """A folder, project, or hub whose name (or other property) raises."""
    def __init__(self, source, *bad):
        self.__dict__.update(vars(source), bad=bad)

    def __getattribute__(self, name):
        if name in super().__getattribute__('__dict__').get('bad', ()):
            raise RuntimeError(ERROR)
        return super().__getattribute__(name)


def moody(name, identity, *bad, **kwargs):
    file = Moody(name, identity, **kwargs)
    file.bad = bad
    return file


class UnreadableItemTests(unittest.TestCase):
    run_export = test_assemblies.ExportTests.run_export
    entries = test_assemblies.ExportTests.entries

    def setUp(self):
        test_assemblies.ExportTests.setUp(self)

    def problems(self, exporter):
        return [(p['path'], p['error'], p.get('items')) for p in exporter.run_info['discovery_errors']]

    def paths(self, exporter):
        return {e['id']: sorted(f['path'] for f in e['files']) for e in exporter.manifest['entries']
                if e['status'] == 'done'}

    def on_disk(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob('*')
                if p.suffix in ('.f3d', '.step', '.png', '.pdf')}

    def test_each_property_leaves_out_only_that_item_and_the_next_run_tries_again(self):
        for extension in ('f3d', 'pdf', 'f2d', 'fbrd'):
            for name in FACTS:
                with self.subTest(extension=extension, property=name):
                    test_assemblies.ExportTests.setUp(self)
                    bad = moody('B', 'b', name, extension=extension)
                    data = fake.data([fake.File('A', 'a'), bad, fake.File('C', 'c')],
                                     [fake.folder('Later', [fake.File('D', 'd')])])
                    exporter, counts = self.run_export(data)
                    self.assertEqual(set(self.entries(exporter)), {'a', 'c', 'd'})
                    self.assertEqual((counts['exported'], counts['failed']), (3, 0))
                    self.assertEqual(self.problems(exporter), [(['Hub', 'Project'], ERROR, 1)])
                    self.assertEqual(exporter.run_info['found'], 3)
                    bad.bad = ()
                    exporter, _ = self.run_export(data)
                    self.assertEqual(set(self.entries(exporter)), {'a', 'b', 'c', 'd'})
                    self.assertEqual(self.problems(exporter), [])

    def test_an_item_whose_date_alone_cannot_be_read_is_saved_without_it(self):
        for extension in ('f3d', 'pdf'):
            with self.subTest(extension=extension):
                test_assemblies.ExportTests.setUp(self)
                bad = moody('B', 'b', 'dateModified', extension=extension)
                exporter, counts = self.run_export(fake.data([bad, fake.File('C', 'c')]))
                entry = self.entries(exporter)['b']
                self.assertEqual((entry['status'], entry['date']), ('done', None))
                self.assertEqual((counts['failed'], self.problems(exporter)), (0, []))

    def test_an_item_that_stops_answering_at_any_read_never_ends_the_run(self):
        for name in FACTS:
            for after in range(1, 6):
                with self.subTest(property=name, after=after):
                    test_assemblies.ExportTests.setUp(self)
                    bad = moody('B', 'b', name)
                    bad.after = after
                    exporter, counts = self.run_export(fake.data([bad, fake.File('C', 'c')]))
                    self.assertEqual(self.entries(exporter)['c']['status'], 'done')
                    self.assertIsNone(exporter.run_info['stopped_reason'])
                    # Never silent: left out, failed (tried again next time), or exported after all.
                    self.assertTrue(exporter.run_info['discovery_errors'] or counts['failed']
                                    or counts['exported'] == 2)

    def test_same_name_keeps_its_path_whichever_run_saw_the_unreadable_one(self):
        for first_bad in (True, False):
            with self.subTest(unreadable_first=first_bad):
                test_assemblies.ExportTests.setUp(self)
                twin = moody('Same', 'a')  # sorted first, so it would take the plain name
                other = fake.File('Same', 'b')
                pdf, pdf_twin = fake.File('Note', 'p', extension='pdf'), moody('Note', 'n', extension='pdf')
                data = fake.data([other, twin, pdf, pdf_twin])
                before = None
                for bad in (first_bad, not first_bad, first_bad, not first_bad):
                    twin.bad = pdf_twin.bad = ('versionNumber',) if bad else ()
                    exporter, counts = self.run_export(data)
                    now = self.paths(exporter)
                    before = before or now
                    self.assertEqual((now['b'], now['p']), (before['b'], before['p']))
                    self.assertFalse(counts.get('moved') or counts.get('renamed') or counts['failed'])

    def test_a_new_version_of_the_same_name_keeps_its_suffix(self):
        twin, other = moody('Same', 'a'), fake.File('Same', 'b')
        data = fake.data([twin, other])
        self.run_export(data)
        base = {i: self.manifest_base(i) for i in 'ab'}
        self.assertNotEqual(base['a'], base['b'])
        twin.bad = ('name',)
        other.versionNumber = other.latestVersionNumber = 4
        exporter, _ = self.run_export(data)
        self.assertEqual(self.manifest_base('b'), base['b'])
        self.assertEqual(self.entries(exporter)['a']['status'], 'done')

    def manifest_base(self, identity):
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        return [e['base'] for e in manifest['entries'] if e['id'] == identity][-1]

    def test_what_was_saved_of_the_unreadable_item_stays_as_it_is(self):
        bad = moody('B', 'b')
        data = fake.data([bad, fake.File('C', 'c')])
        exporter, _ = self.run_export(data)
        files, record = self.on_disk(), self.entries(exporter)['b']
        for name in FACTS:
            bad.bad = (name,)
            exporter, _ = self.run_export(data)
            self.assertEqual(self.on_disk(), files)
            self.assertEqual(self.entries(exporter)['b'], record)

    def test_one_record_for_a_folder_where_nothing_can_be_read(self):
        files = [moody('P%d' % n, 'p%d' % n, 'id') for n in range(500)]
        seen = []
        data = fake.data(folders=[fake.folder('Bad', files), fake.folder('Good', [fake.File('A', 'a')])])
        exporter = core.Exporter(self.root, self.adapter, error_callback=lambda *args: seen.append(args))
        exporter.run(data)
        self.assertEqual(self.problems(exporter), [(['Hub', 'Project', 'Bad'], ERROR, 500)])
        self.assertEqual(len(seen), 1)
        self.assertEqual((self.root / 'export.log').read_text(encoding='utf-8').count(ERROR), 1)
        self.assertEqual(set(self.entries(exporter)), {'a'})

    def test_items_lost_after_the_listing_share_the_folder_record(self):
        files = []
        for n in range(8):  # never several in a row: that would point to the connection
            files += [moody('P%d' % n, 'p%d' % n, 'id'), fake.File('Q%d' % n, 'q%d' % n)]
            files[-2].after = 1
        exporter, counts = self.run_export(fake.data(files))
        self.assertEqual(self.problems(exporter), [(['Hub', 'Project'], ERROR, 8)])
        self.assertEqual((counts['exported'], exporter.run_info['found']), (8, 8))
        self.assertIsNone(exporter.run_info['stopped_code'])

    def test_signed_out_partway_stops_the_run_and_says_so(self):
        gone = []
        files = [fake.File('A%d' % n, 'a%d' % n) for n in range(4)]
        for n in range(200):
            files.append(moody('P%d' % n, 'p%d' % n, *FACTS))
            files[-1].after = 1
            gone.append(files[-1])
        exporter, counts = self.run_export(fake.data(files))
        self.assertEqual(counts['exported'], 4)
        self.assertEqual(exporter.run_info['stopped_code'], 'failing')
        self.assertIn('offline or signed out?', exporter.run_info['stopped_reason'])
        self.assertLess(sum(sum(file.reads.values()) for file in gone if file.reads), 200 * len(FACTS) + 20)
        for file in gone:
            file.bad = ()
        exporter, counts = self.run_export(fake.data(files))
        self.assertEqual((counts['exported'], counts['up_to_date']), (200, 4))

    def test_a_design_saved_during_the_progress_report_is_recorded_as_what_was_exported(self):
        file = fake.File('A', 'a', version=3)
        note = fake.File('N', 'n', version=3, extension='pdf')
        data = fake.data([file, note])
        saved = []

        def progress(state):
            if state['phase'] == 'design' and state['id'] not in saved:
                saved.append(state['id'])
                changed = file if state['id'] == 'a' else note
                changed.versionNumber = changed.latestVersionNumber = 4
        exporter, _ = self.run_export(data, progress=progress)
        self.assertEqual({e['id']: e['version'] for e in exporter.manifest['entries']}, {'a': 4, 'n': 4})
        exporter, counts = self.run_export(data)
        self.assertEqual((counts['exported'], counts['files']), (0, 0))
        file.versionNumber = file.latestVersionNumber = 5
        exporter, _ = self.run_export(data)
        self.assertEqual(sorted((e['version'], e['status']) for e in exporter.manifest['entries'] if e['id'] == 'a'),
                         [(4, 'moved'), (5, 'done')])

    def test_a_chosen_hub_that_cannot_be_read_is_said(self):
        data = fake.data([fake.File('A', 'a')])
        hub = data.dataHubs.item(0)
        data.dataHubs.items[0] = BadPlace(hub, 'name')
        view = autorun.select_hubs(data, [hub.id])
        exporter, counts = self.run_export(view)
        self.assertEqual((counts['exported'], self.problems(exporter)), (0, [([], ERROR, 1)]))
        self.assertEqual(autorun.inventory(view, NS(write=lambda line: None))['counts']['unreadable'], 1)
        # Also when projects are chosen in it, which makes another view of the same data.
        exporter, _ = self.run_export(view, selection=Selection({'project-1': None}))
        self.assertEqual(self.problems(exporter), [([], ERROR, 1)])

    def test_files_a_listing_cannot_hand_out_do_not_take_the_folder_with_them(self):
        def account(bad):
            data = fake.data([fake.File('A%d' % n, 'a%d' % n) for n in range(8)])
            files = data.dataHubs.item(0).dataProjects.item(0).rootFolder.dataFiles
            real = files.item

            def item(index):
                if index in bad:
                    raise RuntimeError(ERROR)
                return real(index)
            files.item = item
            return data
        exporter, counts = self.run_export(account({2, 5}))
        self.assertEqual((counts['exported'], self.problems(exporter)), (6, [(['Hub', 'Project'], ERROR, 2)]))
        test_assemblies.ExportTests.setUp(self)
        exporter, counts = self.run_export(account(set(range(8))))
        self.assertEqual((counts['exported'], self.problems(exporter)), (0, [(['Hub', 'Project'], ERROR, None)]))

    def test_a_whole_folder_left_out_is_not_called_finished(self):
        exporter, counts = self.run_export(fake.data([fake.File('A', 'a')], [BadPlace(fake.folder('X'), 'dataFiles')]))
        data = report.summary(counts, exporter.run_info, exporter.manifest, self.root)
        self.assertEqual(data['headline'], report.NOT_COMPLETE)

    def test_unreadable_folder_project_and_hub(self):
        for bad in ('name', 'id'):
            with self.subTest(property=bad):
                test_assemblies.ExportTests.setUp(self)
                data = fake.data(folders=[BadPlace(fake.folder('X', [fake.File('X', 'x')], identity='x'), bad),
                                          fake.folder('Good', [fake.File('A', 'a')], identity='good')])
                hub = data.dataHubs.item(0)
                hub.dataProjects.items.insert(0, BadPlace(NS(id='p0', name='P', rootFolder=fake.folder()), bad))
                data.dataHubs.items.insert(0, BadPlace(NS(id='h0', name='H', dataProjects=fake.Collection()), bad))
                exporter, _ = self.run_export(data)
                expected = [([], ERROR, 1), (['Hub'], ERROR, 1), (['Hub', 'Project'], ERROR, 1)]
                self.assertEqual(set(self.entries(exporter)), {'a'})
                self.assertEqual(self.problems(exporter), expected)
                listing = autorun.inventory(data, NS(write=lambda line: None))
                self.assertEqual([(p['path'], p['error'], p['items']) for p in listing['unreadable']], expected)
                self.assertEqual(listing['counts']['files'], 1)

    def test_chosen_folder_and_project(self):
        top = fake.folder('Top', [moody('B', 'b', 'versionNumber'), fake.File('A', 'a')], identity='top')
        data = fake.data(folders=[BadPlace(fake.folder('X', identity='x'), 'name'), top])
        data.dataHubs.item(0).dataProjects.items.append(BadPlace(NS(id='p2', name='Two'), 'id'))
        for chosen in ({'project-1': [['Top']]}, {'project-1': None}):
            with self.subTest(chosen=chosen):
                test_assemblies.ExportTests.setUp(self)
                exporter, _ = self.run_export(data, selection=Selection(chosen))
                self.assertEqual(set(self.entries(exporter)), {'a'})
                self.assertIn((['Hub', 'Project', 'Top'], ERROR, 1), self.problems(exporter))
        self.assertEqual(autorun.find_folder(data.dataHubs.item(0).dataProjects.item(0).rootFolder, 'top'),
                         [dict(id='top', name='Top')])
        selection = Selection.from_config(None, {'project-1': ['Top']})
        selection.folder_names = {'project-1': ['Top']}
        autorun.validate_folder_names(data, selection)
        # A chosen project that is not found, beside one that cannot be read: said, not silent.
        test_assemblies.ExportTests.setUp(self)
        exporter, _ = self.run_export(data, selection=Selection({'project-1': None, 'p2': None}))
        self.assertEqual(self.problems(exporter)[0], ([], ERROR, 1))

    def test_design_list(self):
        for bad in ('parentProject', 'versionNumber', 'name', 'id'):
            with self.subTest(property=bad):
                test_assemblies.ExportTests.setUp(self)
                file = moody('B', 'b')
                data = fake.with_parents(fake.data([fake.File('A', 'a'), file, fake.File('C', 'c')]))
                file.bad = (bad,)
                view, _ = autorun.design_list(data, ['a', 'b', 'c'])
                exporter, _ = self.run_export(view)
                self.assertEqual(set(self.entries(exporter)), {'a', 'c'})
                self.assertEqual([p[1:] for p in self.problems(exporter)], [(ERROR, 1)])
                self.assertEqual(autorun.inventory(view, NS(write=lambda line: None))['counts']['unreadable'], 1)

    def test_inventory_lists_the_rest(self):
        for name in FACTS:
            with self.subTest(property=name):
                data = fake.data([fake.File('A', 'a'), moody('B', 'b', name), moody('E', 'e', name),
                                  fake.File('C', 'c')])
                listing = autorun.inventory(data, NS(write=lambda line: None), output=self.root)
                self.assertEqual([f['id'] for f in listing['hubs']['hub-1']['projects']['project-1']['files']],
                                 ['a', 'c'])
                self.assertEqual(listing['unreadable'], [dict(path=['Hub', 'Project'], error=ERROR, items=2)])
                self.assertEqual((listing['counts']['files'], listing['counts']['unreadable']), (2, 1))

    def test_problems_of_the_run_still_stop_it(self):
        def files():
            return fake.data([moody('B', 'b', 'versionNumber'), fake.File('A', 'a'), fake.File('C', 'c')])
        with patch.object(core, 'file_info', side_effect=OSError(errno.ENOSPC, 'No space left on device')):
            exporter, _ = self.run_export(files())
        self.assertEqual(exporter.run_info['stopped_code'], 'disk_full')
        test_assemblies.ExportTests.setUp(self)
        exporter, _ = self.run_export(files(), cancelled=lambda: True)
        self.assertTrue(exporter.run_info['canceled'])
        self.assertEqual(exporter.manifest['entries'], [])
        for error in (MemoryError(), OSError(errno.ENOSPC, 'No space left on device')):
            test_assemblies.ExportTests.setUp(self)
            data = files()
            data.dataHubs.item(0).dataProjects.item(0).rootFolder.dataFiles.item(0).error = error
            with self.assertRaises(type(error)):
                self.run_export(data)
        test_assemblies.ExportTests.setUp(self)

        def progress(state):  # not a property of an item: never taken for one
            raise ValueError('progress')
        with self.assertRaises(ValueError):
            self.run_export(files(), progress=progress)

    def test_said_everywhere_and_never_complete(self):
        exporter, counts = self.run_export(fake.data([moody('B', 'b', 'name'), moody('E', 'e', 'id'),
                                                      fake.File('A', 'a')]))
        text = '2 items could not be read and were left out.'
        data = report.summary(counts, exporter.run_info, exporter.manifest, self.root)
        self.assertNotEqual(data['headline'], 'Finished')
        self.assertIn(text, data['notes'])
        self.assertEqual(data['failures'], [dict(name='Project', reason=ERROR)])
        report.write(exporter)
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        for part in (text, '(2 items)', ERROR, report.ITEMS_STEP, '2 items not read'):
            self.assertIn(part, page)
        self.assertNotIn('folder could not be read', page)
        facts = {}
        status = launcher.summary(self.root, facts)
        status = status if isinstance(status, str) else '\n'.join(status)
        self.assertIn('Unreadable items: 2', status)
        self.assertIn(launcher.NOT_COMPLETE_LINE, status)
        self.assertEqual((facts['discovery_errors'], facts['unreadable_items']), (1, 2))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(launcher.check(self.root), 0)
        self.assertIn('Not complete: in the last export ' + text, output.getvalue())
        self.assertNotIn(ERROR, status + output.getvalue())
        exporter, counts = self.run_export(fake.data([fake.File('A', 'a')]))
        self.assertEqual(report.summary(counts, exporter.run_info, exporter.manifest, self.root)['headline'],
                         'Finished')

    def test_readable_files_are_not_asked_more_often(self):
        # Reads per file of the version before this one: a rerun of a design, and of another file.
        for extension, most in (('f3d', dict(name=5, id=21, versionNumber=4, fileExtension=9)),
                                ('pdf', dict(name=4, id=8, versionNumber=3, fileExtension=14))):
            file = moody('A', 'a', extension=extension)
            data = fake.data([file])
            self.run_export(data)
            file.bad, file.after, file.reads = FACTS, 10 ** 6, Counter()
            self.run_export(data)
            for name in FACTS:
                self.assertLessEqual(file.reads[name], most[name], (extension, name))


if __name__ == '__main__':
    unittest.main()
