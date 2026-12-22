"""What an export could not read or left out stays reported until a later export has looked there again."""
import contextlib
import copy
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake, test_assemblies, test_autorun
from tests.status_schema import validate as validate_status
from tests.test_launcher import launcher
from tests.test_manifest_schema import validate
from tests.test_unfinished_uploads import LOCAL, CoreTime
from tests.test_unreadable_item import BadPlace, moody
from fusion_bulk_export import core, gaps, report
from fusion_bulk_export.autorun import design_list, select_hubs
from fusion_bulk_export.core import Exporter, Selection
from fusion_bulk_export.jobs import Service

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'docs/manifest-schema.json').read_text(encoding='utf-8'))
LINE = 'From an earlier export, not looked at again since: '


class Unlisted:
    """A folder collection that cannot be listed."""
    @property
    def count(self):
        raise RuntimeError('No access')


def project(number, files=(), folders=()):
    return NS(id='p%d' % number, name='Project %d' % number,
              rootFolder=fake.folder(files=files, folders=folders, identity='root-%d' % number))


def account(*projects):
    return NS(dataHubs=fake.Collection(NS(id='h1', name='Hub', dataProjects=fake.Collection(*projects))))


def only(*projects):
    return Selection({identity: None for identity in projects})


class GapCase(unittest.TestCase):
    def setUp(self):
        test_assemblies.ExportTests.setUp(self)
        pause = patch.object(core, 'time', CoreTime(sleep=lambda seconds: None))
        pause.start()
        self.addCleanup(pause.stop)
        self.bad = moody('Bad', 'bad', 'name')
        self.one = project(1, [fake.File('A', 'a'), self.bad])
        self.two = project(2, [fake.File('B', 'b')])
        self.data = account(self.one, self.two)

    def export(self, *projects, data=None, **options):
        exporter = Exporter(self.root, self.adapter)
        options.setdefault('selection', only(*projects) if projects else None)
        self.counts = exporter.run(data or self.data, **options)
        self.run, self.exporter = exporter.run_info, exporter
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        validate(self.manifest, SCHEMA, SCHEMA)
        return self.earlier()

    def earlier(self):
        return [(r['path'], r.get('folder', False), r.get('items', 0), r.get('unfinished_uploads', 0))
                for r in self.manifest.get('earlier_gaps', [])]

    def own(self):
        return [(p['path'], p.get('items')) for p in self.run['discovery_errors']]

    def status(self):
        facts = {}
        text = '\n'.join(launcher.summary(self.root, facts))
        validate_status(facts)
        return text, facts

    def check(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = launcher.main(['check', str(self.root)])
        return code, stream.getvalue()


GAP = [(['Hub', 'Project 1'], False, 1, 0)]


class CarryOverTests(GapCase):
    def test_another_project_keeps_the_gap_and_its_own_project_replaces_it(self):
        self.assertEqual(self.export('p1'), [])
        self.assertEqual(self.own(), [(['Hub', 'Project 1'], 1)])
        for _ in range(3):
            self.assertEqual(self.export('p2'), GAP)
            self.assertEqual(self.own(), [])
        self.assertEqual(self.export('p1'), [])  # still unreadable: this run's own again
        self.assertEqual(self.own(), [(['Hub', 'Project 1'], 1)])
        self.export('p2')
        self.bad.bad = ()
        self.assertEqual(self.export('p1'), [])
        self.assertEqual((self.own(), self.export('p2')), ([], []))
        self.assertNotIn('earlier_gaps', self.manifest)

    def test_the_other_order_and_both_projects_with_gaps(self):
        self.two.rootFolder.dataFiles.items.append(moody('Worse', 'worse', 'id'))
        self.assertEqual(self.export('p2'), [])
        self.assertEqual(self.export('p1'), [(['Hub', 'Project 2'], False, 1, 0)])
        self.assertEqual(self.own(), [(['Hub', 'Project 1'], 1)])
        self.assertEqual(self.export('p2'), GAP)

    def test_everything_replaces_all_of_it(self):
        self.export('p1')
        self.export('p2')
        self.assertEqual(self.export(), [])
        self.assertEqual(self.own(), [(['Hub', 'Project 1'], 1)])

    def test_every_reader_says_the_same_and_the_run_stays_true(self):
        self.export('p1')
        self.export('p2')
        line = LINE + ('1 place could not be read in full (1 item left out). Export those projects or folders '
                       'again; the report lists them.')
        page, table = report.write(self.exporter, self.counts)
        html = page.read_text(encoding='utf-8')
        self.assertIn('<h2>Finished</h2>', html)
        self.assertEqual(html.count(line), 1)
        self.assertIn(report.EARLIER_NOTE, html)
        self.assertNotIn('not read', html.split('In this folder:')[1].split('</div>')[0])
        self.assertIn(report.EARLIER_NOTE, table.read_text(encoding='utf-8-sig'))
        data = report.summary(self.counts, self.run, self.manifest, '')
        self.assertEqual((data['headline'], data['failures'], data['notes'].count(line)), ('Finished', [], 1))
        text, facts = self.status()
        self.assertEqual(text.count(line), 1)
        self.assertIn('Unreadable folders: 0', text)
        self.assertEqual((facts['discovery_errors'], facts['unreadable_items']), (0, 0))
        self.assertEqual((facts['earlier_discovery_errors'], facts['earlier_unreadable_items']), (1, 1))
        self.assertNotIn('earlier_unfinished_uploads', facts)
        code, text = self.check()
        self.assertEqual((code, text.count('Not complete. ' + line)), (0, 1))
        self.assertNotIn('Not complete: in the last export', text)

    def test_canceled_before_the_place(self):
        self.export('p1')
        self.export('p2')
        first = self.data.dataHubs.items[0].dataProjects.items
        first.reverse()  # project 2 comes first
        self.assertEqual(self.export(cancelled=lambda: True), GAP)
        first.reverse()
        for stop_at in ('a', 'b'):  # inside project 1's folder, then after it
            with self.subTest(stop_at=stop_at):
                self.export('p2')
                seen = []
                self.export(progress=lambda state: seen.append(state.get('id')), cancelled=lambda: stop_at in seen)
                self.assertTrue(self.run['canceled'])
                # Reported either way: once, and by the run itself, which found it again.
                self.assertEqual((self.earlier(), self.own()), ([], [(['Hub', 'Project 1'], 1)]))

    def test_canceled_in_the_folder_keeps_what_was_readable_but_had_no_turn(self):
        self.export('p1')
        self.export('p2')
        self.bad.bad = ()
        seen = []
        self.export('p1', progress=lambda state: seen.append(state.get('id')), cancelled=lambda: 'a' in seen)
        self.assertEqual((self.earlier(), self.own()), (GAP, []))
        self.assertEqual(self.export('p1'), [])

    def test_a_limit_before_the_place_and_in_it(self):
        for recent in (False, True):
            with self.subTest(recent_first=recent):
                GapCase.setUp(self)
                self.data.dataHubs.items[0].dataProjects.items.reverse()  # project 2 comes first
                self.two.rootFolder.dataFiles.items[0].dateModified += 5
                self.export('p1')
                self.bad.bad = ()
                fake.earlier(self.two.rootFolder.dataFiles.items[0])

                def limited(limit):
                    exporter = Exporter(self.root, self.adapter)
                    exporter.recent_first = recent
                    exporter.run(self.data, limit=limit)
                    self.manifest = exporter.manifest
                    self.assertTrue(exporter.run_info['limit_reached'])
                    return self.earlier()
                self.assertEqual(limited(1), GAP)
                self.assertEqual(self.export(), [])

    def test_a_design_left_for_the_next_run_by_the_limit_keeps_the_gap(self):
        self.export('p1')
        self.bad.bad = ()
        self.one.rootFolder.dataFiles.items.insert(0, fake.File('New', 'new'))
        self.assertEqual(self.export('p1', limit=1), GAP)
        self.assertEqual(self.export('p1'), [])

    def test_a_run_of_tool_libraries_only_looks_at_nothing(self):
        self.export('p1')
        self.assertEqual(self.export(designs=False), GAP)

    def test_a_run_that_fails_loses_nothing(self):
        self.export('p1')
        hubs = self.data.dataHubs
        self.data.dataHubs = Unlisted()
        with self.assertRaises(RuntimeError):
            self.export()
        self.data.dataHubs = hubs
        self.assertEqual(self.export('p2'), GAP)


class FolderTests(GapCase):
    def setUp(self):
        super().setUp()
        self.bad.bad = ()
        self.inner = fake.folder('Inner', [fake.File('C', 'c'), moody('X', 'x', 'name')], identity='inner')
        self.outer = fake.folder('Outer', [fake.File('D', 'd')], [self.inner], identity='outer')
        self.side = fake.folder('Side', [fake.File('E', 'e')], identity='side')
        self.one.rootFolder.dataFolders.items = [self.outer, self.side]
        self.gap = [(['Hub', 'Project 1', 'Outer', 'Inner'], False, 1, 0)]

    def folder(self, *path):
        return self.export(selection=Selection({'p1': [[dict(id=part) for part in path]]}))

    def mend(self):
        self.inner.dataFiles.items[1].bad = ()

    def test_another_folder_keeps_it_and_the_folder_above_settles_it(self):
        self.export('p1')
        self.assertEqual(self.folder('side'), self.gap)
        self.mend()
        self.assertEqual(self.folder('outer'), [])

    def test_a_folder_only_passed_on_the_way_keeps_its_gap(self):
        self.outer.dataFiles.items.append(moody('Y', 'y', 'name'))
        self.mend()
        self.export('p1')
        outer = [(['Hub', 'Project 1', 'Outer'], False, 1, 0)]
        self.assertEqual(self.folder('outer', 'inner'), outer)
        self.assertEqual(self.folder('outer', 'inner'), outer)
        self.outer.dataFiles.items.pop()
        self.assertEqual(self.folder('outer'), [])

    def test_a_whole_folder_with_items_is_one_record(self):
        self.inner.dataFolders = Unlisted()
        self.export('p1')
        self.assertEqual(len(self.own()), 2)
        self.assertEqual(self.export('p2'), [(self.gap[0][0], True, 1, 0)])
        name = [row['name'] for row in report.items(self.manifest) if row['status'] == 'unreadable']
        self.assertEqual(name, ['(folder and 1 item)'])

    def test_renamed_places_are_recognized(self):
        self.export('p1')
        self.export('p2')
        self.one.name, self.outer.name, self.inner.name = 'Renamed', 'New outer', 'New inner'
        self.assertEqual(self.export('p2'), self.gap)
        self.mend()
        self.assertEqual(self.export('p1'), [])

    def test_a_moved_folder_is_recognized_where_it_is_now(self):
        self.export('p1')
        self.outer.dataFolders.items = []
        self.side.dataFolders.items = [self.inner]
        self.assertEqual(self.export('p2'), self.gap)
        self.assertEqual(self.export('p1'), [])
        self.assertEqual(self.own(), [(['Hub', 'Project 1', 'Side', 'Inner'], 1)])

    def test_a_deleted_folder_leaves_no_gap_once_its_project_is_exported(self):
        for gone in ('inner', 'outer'):
            with self.subTest(gone=gone):
                FolderTests.setUp(self)
                self.export('p1')
                (self.outer if gone == 'inner' else self.one.rootFolder).dataFolders.items.pop(0)
                self.assertEqual(self.folder('side'), self.gap)
                if gone == 'inner':  # it may have been moved beside the chosen folder
                    self.assertEqual(self.folder('outer'), self.gap)
                self.assertEqual(self.export('p1'), [])

    def test_a_run_cut_off_does_not_take_a_folder_for_deleted(self):
        self.export('p1')
        self.one.rootFolder.dataFolders.items.pop(0)
        self.two.rootFolder.dataFiles.items.append(fake.File('F', 'f'))
        self.assertEqual(self.export(limit=1), self.gap)

    def test_a_folder_whose_parent_cannot_be_listed_is_covered_by_the_parents_gap(self):
        self.export('p1')
        self.outer.dataFolders = Unlisted()
        self.assertEqual(self.export('p1'), [])
        self.assertEqual(self.own(), [(['Hub', 'Project 1', 'Outer'], None)])
        self.assertEqual(self.export('p2'), [(['Hub', 'Project 1', 'Outer'], True, 0, 0)])

    def unlisted_once(self, place, name, collection=None):
        """The gap of a whole place, which can be read again afterwards."""
        self.mend()
        kept = getattr(place, name)
        setattr(place, name, collection or Unlisted())
        self.export('p1')
        setattr(place, name, kept)

    def test_a_run_cut_off_below_a_folder_keeps_the_folders_gap(self):
        for newest_first in (False, True):
            for kept_files in (True, False):
                with self.subTest(newest_first=newest_first, kept_files=kept_files):
                    FolderTests.setUp(self)
                    if not kept_files:
                        self.outer.dataFiles.items = []
                    self.unlisted_once(self.outer, 'dataFolders')
                    self.side.dataFiles.items.append(fake.File('E2', 'e2'))
                    self.side.dataFiles.items[-1].dateModified += 9
                    exporter = Exporter(self.root, self.adapter)
                    exporter.recent_first = newest_first
                    exporter.run(self.data, limit=1, selection=only('p1'))
                    if any(e['id'] == 'c' for e in exporter.manifest['entries']):
                        continue  # saved after all
                    self.assertEqual(self.export('p2'), [(['Hub', 'Project 1', 'Outer'], True, 0, 0)])
                    self.assertEqual((self.export('p1'), self.export('p2')), ([], []))

    def test_only_the_files_of_a_folder_do_not_settle_what_is_below_it(self):
        self.unlisted_once(self.outer, 'dataFolders')
        outer = [(['Hub', 'Project 1', 'Outer'], True, 0, 0)]
        self.assertEqual(self.export(selection=Selection({'p1': [[dict(id='outer'), '']]})), outer)
        self.assertEqual(self.folder('outer'), [])

    def test_one_folder_does_not_settle_its_whole_project(self):
        self.mend()
        projects = self.data.dataHubs.items[0].dataProjects.items
        projects[0] = BadPlace(self.one, 'id')
        self.export('p1', 'p2')
        projects[0] = self.one
        self.assertEqual(len(self.folder('side')), 1)
        self.assertEqual(self.export('p1'), [])

    def test_no_hubs_at_all_settle_nothing(self):
        self.mend()
        projects = self.data.dataHubs.items[0].dataProjects.items
        projects[0] = BadPlace(self.one, 'name')
        self.export()
        projects[0] = self.one
        self.assertEqual(self.export(data=NS(dataHubs=fake.Collection())), [(['Hub'], False, 1, 0)])
        self.assertEqual(self.export(), [])

    def test_a_folder_moved_beside_the_chosen_one_keeps_its_gap(self):
        self.export('p1')
        self.mend()
        self.outer.dataFolders.items, self.side.dataFolders.items = [], [self.inner]
        self.assertEqual(self.folder('outer'), self.gap)
        self.assertEqual(self.export('p1'), [])

    def test_a_deleted_project_leaves_no_gap_once_everything_is_exported(self):
        self.export('p1')
        self.assertEqual(self.export('p2'), self.gap)
        self.data.dataHubs.items[0].dataProjects.items.remove(self.one)
        self.assertEqual(self.export('p2'), self.gap)
        self.assertEqual(self.export(), [])

    def test_a_project_that_may_be_the_unreadable_one_is_not_taken_for_deleted(self):
        self.export('p1')
        projects = self.data.dataHubs.items[0].dataProjects.items
        projects[0] = BadPlace(self.one, 'id')
        self.assertEqual(self.export('p2'), self.gap)

    def test_a_chosen_folder_that_is_gone_is_that_runs_own_only(self):
        self.export('p2')
        self.folder('nowhere')
        self.assertEqual(len(self.own()), 1)
        self.assertEqual(self.export('p2'), [])

    def test_folders_of_the_same_name_stay_apart(self):
        twin = fake.folder('Side', [moody('Z', 'z', 'name')], identity='twin')
        self.one.rootFolder.dataFolders.items = [self.side, twin]
        self.export('p1')
        self.assertEqual(len(self.folder('side')), 1)
        twin.dataFiles.items[0].bad = ()
        self.assertEqual(self.folder('twin'), [])


class HubTests(GapCase):
    def test_a_project_the_hub_could_not_hand_out_needs_a_run_of_everything(self):
        self.bad.bad = ()
        projects = self.data.dataHubs.items[0].dataProjects.items
        projects[0] = BadPlace(self.one, 'name')
        self.export()
        self.assertEqual(self.own(), [(['Hub'], 1)])
        projects[0] = self.one
        self.assertEqual(self.export('p2'), [(['Hub'], False, 1, 0)])  # nobody looked into project 1
        self.assertEqual(self.export(), [])

    def test_a_chosen_project_that_was_not_found_goes_once_it_is_exported(self):
        self.bad.bad = ()
        projects = self.data.dataHubs.items[0].dataProjects.items
        projects[0] = BadPlace(self.one, 'id')
        self.export('p1', 'p2')
        self.assertEqual(self.own(), [([], 1)])
        projects[0] = self.one
        self.assertEqual(self.export('p2'), [([], False, 1, 0)])
        self.assertEqual(self.export('p1'), [])

    def test_a_run_of_one_hub_says_nothing_about_the_others(self):
        other = NS(id='h2', name='Other', dataProjects=fake.Collection(project(3, [fake.File('F', 'f')])))
        self.data.dataHubs.items.append(other)
        self.export('p1')
        self.assertEqual(self.export(data=select_hubs(self.data, ['h2'])), GAP)
        self.data.dataHubs.items.pop(0)  # the person left the first hub
        self.assertEqual(self.export(data=select_hubs(self.data, ['h2'])), GAP)
        self.assertEqual(self.export(), [])

    def test_signed_out_is_not_a_deleted_account(self):
        self.export('p1')
        self.assertEqual(self.export(data=NS(dataHubs=fake.Collection())), GAP)


class UploadTests(GapCase):
    def test_an_unfinished_upload_is_kept_too(self):
        self.bad.bad = ()
        self.bad.id = LOCAL
        self.export('p1')
        self.assertEqual(self.run['unfinished_uploads'], 1)
        self.assertIn('Not complete: in the last export 1 design was still being uploaded', self.check()[1])
        self.assertEqual(self.export('p2'), [(['Hub', 'Project 1'], False, 0, 1)])
        self.assertNotIn('unfinished_uploads', self.run)
        text, facts = self.status()
        self.assertIn(LINE + '1 design was still being uploaded. Export', text)
        self.assertEqual(facts['earlier_unfinished_uploads'], 1)
        self.assertNotIn('unfinished_uploads', facts)
        self.assertNotIn('Synthetic Person', (self.root / 'manifest.json').read_text(encoding='utf-8'))
        self.bad.id = 'bad'
        self.assertEqual(self.export('p1'), [])

    def test_a_folder_after_the_limit_keeps_its_upload(self):
        self.bad.bad = ()
        self.bad.id = LOCAL
        self.one.rootFolder.dataFiles.items = [self.bad]
        self.export('p1')
        self.data.dataHubs.items[0].dataProjects.items.reverse()
        self.two.rootFolder.dataFiles.items.append(fake.File('F', 'f'))
        self.assertEqual(self.export(limit=2), [(['Hub', 'Project 1'], False, 0, 1)])


class DesignListTests(GapCase):
    """A list of design ids never looks at a whole folder: its gaps go with their designs."""
    def listed(self, *identities):
        return self.export(data=design_list(fake.with_parents(self.data), list(identities))[0])

    def test_a_gap_goes_with_the_design_it_stands_for(self):
        self.bad.bad, self.bad.after = ('versionNumber',), 0
        self.listed('a', 'bad')
        self.assertEqual(self.own(), [(['Hub', 'Project 1'], 1)])
        self.assertEqual(self.listed('b'), GAP)
        self.assertEqual(self.listed('a'), GAP)
        self.bad.bad = ()
        self.assertEqual(self.listed('bad'), [])

    def test_a_design_list_does_not_settle_a_folder(self):
        self.export('p1')
        self.assertEqual(self.listed('a', 'b'), GAP)

    def test_a_linked_design_still_uploading_goes_with_its_assembly(self):
        self.bad.bad = ()
        part = fake.File('Part', LOCAL)
        assembly = fake.File('Assembly', 'assembly', references=1)
        assembly.childReferences = fake.Collection(part)
        self.two.rootFolder.dataFiles.items += [assembly, part]
        self.listed('assembly')
        self.assertEqual(self.run['unfinished_uploads'], 1)
        self.assertEqual(self.listed('a'), [([], False, 0, 1)])
        self.assertNotIn('Synthetic Person', json.dumps(self.manifest))
        part.id = 'part'
        links, assembly.childReferences = assembly.childReferences, Unlisted()
        self.assertEqual(self.listed('assembly'), [([], False, 0, 1)])  # the part was not looked for
        assembly.childReferences = links
        self.assertEqual(self.listed('assembly'), [])


class ManifestTests(GapCase):
    def make_old(self):
        """The folder as a version without earlier_gaps, ids, and upload_gaps wrote it."""
        self.manifest.pop('earlier_gaps', None)
        for run in self.manifest['runs']:
            run.pop('upload_gaps', None)
            for problem in run['discovery_errors']:
                problem.pop('ids', None)
        for name in ('manifest.json', 'manifest.json.recovery'):
            (self.root / name).write_text(json.dumps(self.manifest), encoding='utf-8')

    def test_an_old_manifest_reads_as_before_and_its_last_gaps_are_taken_over(self):
        self.export('p1')
        self.make_old()
        text, facts = self.status()
        self.assertNotIn('earlier', ''.join(facts))
        self.assertNotIn(LINE, text)
        self.one.name = 'Renamed since'
        self.assertEqual(self.export('p2'), GAP)
        self.assertEqual(self.manifest['earlier_gaps'][0]['ids'], ['h1', 'p1'])  # from the exported designs
        self.bad.bad = ()
        self.assertEqual(self.export('p1'), [])

    def test_names_alone_are_matched_and_go_with_a_run_of_everything(self):
        self.one.rootFolder.dataFiles.items = [self.bad]  # nothing exported tells the project's id
        for chosen, left in ((('p1',), []), ((), [])):
            for renamed in (False, bool(not chosen)):
                with self.subTest(chosen=chosen, renamed=renamed):
                    self.bad.bad, self.one.name = ('name',), 'Project 1'
                    self.export('p1')
                    self.make_old()
                    self.assertEqual(self.export('p2'), GAP)
                    self.bad.bad = ()
                    if renamed:
                        self.one.name = 'Renamed'
                    self.assertEqual(self.export(*chosen), left)

    def test_odd_records_are_passed_over(self):
        self.export('p2')
        self.manifest['earlier_gaps'] = [None, {}, dict(path=['Hub'], ids=None, items='x')]
        self.manifest['runs'][-1]['discovery_errors'] = [dict(path='', error='unreadable'), 3]
        (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        exporter = Exporter(self.root, self.adapter)
        exporter.run(self.data, selection=only('p2'))
        self.manifest = exporter.manifest
        self.assertEqual(self.earlier(), [([], True, 0, 0)])

    def test_damaged_records_stop_neither_the_export_nor_the_readers(self):
        place = dict(path=['Hub', 'Project 1'], ids=['h1', 'p1'], items=1)
        damaged = [5, 'x', True, dict(a=1), [None], [[]], [dict(place, path=5)], [dict(place, path=[['q'], {}])],
                   [dict(place, ids=5)], [dict(place, ids=[['z'], {}])], [dict(place, items='x')],
                   [dict(place, items=1.5)], [dict(place, items=-1)], [dict(place, waits_for=5)],
                   [dict(place, waits_for=[[1]])], [dict(place, waits_for=[3])], [dict(place, error=5)]]
        for records in damaged:
            with self.subTest(records=records):
                test_assemblies.ExportTests.setUp(self)
                self.export('p2')
                self.manifest['earlier_gaps'] = records
                self.manifest['runs'][-1]['discovery_errors'] = [dict(path=['Hub'], ids=5, items=1, waits_for=7,
                                                                      error='x')]
                (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
                self.status()
                self.assertEqual(self.check()[0], 0)
                report.write(NS(root=self.root, manifest=copy.deepcopy(self.manifest), run_info={}), {})
                Exporter(self.root, self.adapter).run(self.data, selection=only('p2'))
                exporter = Exporter(self.root, self.adapter)
                exporter.run(self.data)
                self.assertNotIn('earlier_gaps', exporter.manifest)

    def test_the_same_place_by_name_and_by_id_goes_at_once(self):
        self.export('p2')
        place = dict(path=['Hub', 'Project 1'], items=1, error='x')
        self.manifest['earlier_gaps'] = [dict(place, ids=[None, None]), dict(place, ids=['h1', 'p1'])]
        (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        self.assertEqual(self.export(), [])

    def test_a_job_result_older_or_newer_than_the_last_export(self):
        self.export('p1')
        run = self.manifest['runs'][-1]
        result = dict(mode='export', counts={}, errors=[], discovery_errors=0, unfinished_uploads=3)

        def facts(began, ended, **more):
            (self.root / 'autorun-result.json').write_text(
                json.dumps(dict(result, started=began, finished=ended, **more)), encoding='utf-8')
            found = self.status()[1]
            return tuple(found.get(key, 0) for key in ('discovery_errors', 'earlier_discovery_errors',
                                                       'unfinished_uploads'))
        self.assertEqual(facts(run['started'], '9'), (0, 0, 3))  # its own result
        self.assertEqual(facts('8', '9', mode='inventory'), (0, 1, 3))  # an inventory after the export
        self.assertEqual(facts('0', '1'), (1, 0, 0))  # an export from the toolbar after the job

    def test_five_thousand_folders_with_gaps_in_under_a_second(self):
        manifest = dict(schema=2, entries=[], runs=[dict(discovery_errors=[
            dict(path=['Hub', 'Project 1', 'F%d' % (n % 50), 'S%d' % n], ids=['h1', 'p1', 'f%d' % (n % 50), 's%d' % n],
                 error='No access', items=1) for n in range(5000)])])
        selection = only('p1')
        tops = [fake.folder('F%d' % top, folders=[fake.folder('S%d' % n, identity='s%d' % n)
                                                  for n in range(top, 5000, 50)], identity='f%d' % top)
                for top in range(50)]
        data = account(project(1, folders=tops), self.two)
        began = time.process_time()
        kept = gaps.EarlierGaps(copy.deepcopy(manifest))
        kept.finish(False)
        self.assertEqual(len(kept.records), 5000)
        manifest['earlier_gaps'] = list(kept.records.values())
        self.assertEqual(gaps.gap_counts(gaps.earlier_gaps(manifest))['earlier_unreadable_items'], 5000)
        report.summary({}, {}, manifest, '')
        carried = time.process_time() - began
        for _ in core.walk(data, lambda where, error: None, selection, gaps=kept):
            pass
        kept.finish(False)
        self.assertEqual(kept.records, {})
        self.assertLess(carried, 1)
        self.assertLess(time.process_time() - began, 2)
        self.assertLess(len(json.dumps(manifest['earlier_gaps'])), 5000 * 200)


class ResultTests(unittest.TestCase):
    run_with = test_autorun.AutorunTests.run_with

    def setUp(self):
        test_autorun.AutorunTests.setUp(self)

    def test_the_result_counts_them_apart(self):
        self.run_with()
        path = self.output / 'manifest.json'
        manifest = json.loads(path.read_text(encoding='utf-8'))
        manifest['earlier_gaps'] = [dict(path=['Gone', 'P'], ids=['h9', 'p9'], items=2, unfinished_uploads=1)]
        manifest['checkpoint'] += 1
        path.write_text(json.dumps(manifest), encoding='utf-8')
        self.app.data.dataHubs.items.append(NS(id='h9', name='Gone', dataProjects=fake.Collection(
            NS(id='p9', name='P', rootFolder=fake.folder()), NS(id='p8', name='Q', rootFolder=fake.folder()))))
        result = self.run_with(projects=['p8'])
        self.assertEqual(result['errors'], [])
        self.assertEqual((result['discovery_errors'], result['unreadable_items']), (0, 0))
        self.assertEqual((result['earlier_discovery_errors'], result['earlier_unreadable_items'],
                          result['earlier_unfinished_uploads']), (1, 2, 1))
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(launcher.main(['status', str(self.output), '--json']), 0)
        facts = json.loads(stream.getvalue())
        self.assertEqual({key: facts[key] for key in facts if key.startswith('earlier')},
                         {key: result[key] for key in result if key.startswith('earlier')})

    def test_a_job_says_it_apart(self):
        status = dict(progress={})
        finished = []
        service = NS(finish=lambda status, state, reason, message, code: finished.append((state, message)),
                     done_message=Service.done_message)
        root = Path(self.output)
        Service.conclude(service, NS(action='export'), status, dict(
            counts=dict(exported=1), earlier_discovery_errors=2, earlier_unfinished_uploads=1), NS(total=None), root)
        self.assertEqual(finished[0][0], 'done')
        self.assertIn(LINE + '2 places could not be read in full and 1 design was still being uploaded.',
                      finished[0][1])


if __name__ == '__main__':
    unittest.main()
