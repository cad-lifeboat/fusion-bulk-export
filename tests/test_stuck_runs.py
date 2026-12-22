"""Runs that must get past what stopped the last one: a design that closes Fusion, a limit used up
by repeats, items that cannot be read twice, and saved files that a failed attempt must not forget."""
import errno
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.fusion_time import use_virtual_time
from tests.status_schema import validate as validate_status
from tests.test_launcher import launcher
from tests.test_manifest_schema import validate
from tests.test_unreadable_item import FACTS, moody
from fusion_bulk_export import checks, core, fusion, report
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter
from fusion_bulk_export.jobs import Service
from fusion_bulk_export.journal import Journal

DOCS = Path(__file__).resolve().parents[1] / 'docs'
BASE = 1700000000


class Closed(BaseException):
    """Fusion closed: nothing after this moment reaches the disk (see Base.export)."""


def design(identity, version=1, day=0, name=None, kind=fake.File, **options):
    file = kind(name or identity.title(), identity, version=version, **options)
    file.dateModified = BASE + day * 86400
    fake.earlier(file)
    return file


class Base(unittest.TestCase):
    def setUp(self):
        use_virtual_time(self)
        temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'out'
        self.after_close = Path(temp.name).resolve() / 'closed'
        self.documents = fake.Documents()
        self.adapter = FusionAdapter(NS(documents=self.documents))
        self.closers = set()  # (id, version) of what closes Fusion as it opens
        self.no_step = set()  # (id, version) of what Fusion writes no STEP for
        self.opened = []
        opening, writing = self.documents.open, fake.Manager.execute

        def open_file(file, visible):
            item = (file.id, file.versionNumber)
            self.opened.append(item)
            if item in self.closers:
                self.close_fusion()
            return opening(file, visible)

        def execute(manager, path):
            if path.endswith('.step') and (manager.file.id, manager.file.versionNumber) in self.no_step:
                return False
            return writing(manager, path)
        self.documents.open = open_file
        for target in (patch.object(fake.Manager, 'execute', execute),
                       patch.object(fusion.adsk, 'doEvents', fake.do_events),
                       patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0)):
            target.start()
            self.addCleanup(target.stop)

    def close_fusion(self):
        """The process ends here: what the folder holds now is what the next run finds."""
        shutil.copytree(str(self.root), str(self.after_close))
        raise Closed()

    def export(self, data, recent_first=False, retry=False, setup=None, **options):
        """One run. When Fusion closes in it, the folder is put back to how it was at that moment
        and None is returned."""
        self.opened = []
        exporter = Exporter(self.root, self.adapter)
        exporter.recent_first, exporter.retry_drawings = recent_first, retry
        if setup:
            setup(exporter)
        counts = None
        try:
            counts = exporter.run(data, **options)
        except Closed:
            pass
        self.exporter = exporter
        closed = self.after_close.exists()
        if closed:
            shutil.rmtree(str(self.root))
            os.replace(str(self.after_close), str(self.root))
            (self.root / 'export.lock').unlink()
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        schema = json.loads((DOCS / 'manifest-schema.json').read_text(encoding='utf-8'))
        validate(self.manifest, schema, schema)
        return counts

    def saved(self):
        return {(e['id'], e['version']) for e in self.manifest['entries'] if e['status'] == 'done'}

    def entry(self, identity, version=None):
        found = [e for e in self.manifest['entries'] if e['id'] == identity and version in (None, e['version'])]
        self.assertEqual(len(found), 1, found)
        return found[0]

    def on_disk(self):
        return {p.relative_to(self.root).as_posix() for p in self.root.rglob('*')
                if p.suffix in ('.f3d', '.step', '.png', '.pdf', '.dxf', '.dwg', '.brd', '.sch', '.txt')}

    def recorded(self):
        return {info['path'] for e in self.manifest['entries'] for info in core.recorded_files(e)} | {
            info['moved_to'] for e in self.manifest['entries'] for info in e.get('moved_files') or []}

    def status(self):
        facts = {}
        text = '\n'.join(launcher.summary(self.root, facts))
        validate_status(facts)
        return text, facts


class ClosedFusionTests(Base):
    """2. A design or version that closes Fusion."""
    def run_until_done(self, data, runs=6, **options):
        closed = 0
        for _ in range(runs):
            counts = self.export(data, **options)
            if counts is not None:
                return closed, counts
            closed += 1
        self.fail('Fusion closed in every run')

    def test_everything_else_is_saved_in_every_order(self):
        for recent_first in (False, True):
            for position in range(4):
                with self.subTest(recent_first=recent_first, position=position):
                    Base.setUp(self)
                    files = [design('d%d' % n, day=9 - n) for n in range(4)]
                    bad = files[position]
                    self.closers = {(bad.id, 1)}
                    data = fake.data(files[:2] + [fake.File('Note', 'note', extension='txt')],
                                     [fake.folder('Below', files[2:])])
                    closed, counts = self.run_until_done(data, recent_first=recent_first)
                    self.assertEqual(closed, 2)
                    self.assertEqual(self.saved(), {(f.id, 1) for f in files if f is not bad} | {('note', 3)})
                    self.assertEqual((counts['failed'], self.opened), (1, []))
                    entry = self.entry(bad.id)
                    self.assertEqual((entry['status'], entry['closed_fusion']), ('failed', 2))
                    self.assertIn('left out', entry['error'])

    def test_the_second_run_takes_it_after_drawings_and_other_files_and_says_why(self):
        bad, good = design('bad'), design('good')
        sheet = fake.File('Sheet', 'sheet', extension='f2d')
        data = fake.data([bad, good, sheet, fake.File('Note', 'note', extension='txt')])
        self.closers = {('bad', 1)}

        def drawings(exporter):
            exporter.drawings = True
        self.assertIsNone(self.export(data, setup=drawings))
        self.assertIsNone(self.export(data, setup=drawings))
        self.assertEqual(self.opened, [('good', 1), ('sheet', 3), ('bad', 1)])
        self.assertEqual(self.saved(), set())  # all still in the journal
        exporter = Exporter(self.root, self.adapter)
        done = {e['id'] for e in exporter.manifest['entries'] if e['status'] == 'done'}
        self.assertEqual(done, {'good', 'sheet', 'note'})

    def test_closed_once_by_anything_else_it_is_only_taken_last(self):
        a, b = (files := [design(n) for n in 'abc'])[:2]
        self.closers = {('a', 1)}
        self.assertIsNone(self.export(fake.data(files)))
        self.closers = set()  # it was a power cut, or the person closed Fusion
        reasons = []

        def progress(state):
            if state['phase'] == 'design' and state['id'] == 'b':
                reasons.append([e['error'] for e in self.running.manifest['entries'] if e['id'] == 'a'])
        counts = self.export(fake.data(files), progress=progress, setup=lambda e: setattr(self, 'running', e))
        self.assertEqual(self.opened, [('b', 1), ('c', 1), ('a', 1)])
        self.assertIn('Fusion closed', reasons[0][0])
        self.assertIn('after everything else', reasons[0][0])
        self.assertEqual((counts['exported'], counts['failed']), (3, 0))
        self.assertNotIn('closed_fusion', self.entry('a'))
        # It no longer has a mark: its next version is in its usual place.
        a.versionNumber = 2
        b.versionNumber = 2
        self.export(fake.data(files))
        self.assertEqual(self.opened, [('a', 2), ('b', 2)])

    def test_a_new_version_is_tried_again_and_old_marks_do_not_pile_up(self):
        bad, good = design('bad'), design('good')
        for version in range(1, 6):
            bad.versionNumber = version
            self.closers = {('bad', version)}
            self.run_until_done(fake.data([bad, good]))
            self.assertEqual(self.entry('bad')['version'], version)
            self.assertEqual(self.entry('bad')['closed_fusion'], 2)
        bad.versionNumber, self.closers = 6, set()
        counts = self.export(fake.data([bad, good]))
        self.assertEqual((counts['exported'], counts['failed']), (1, 0))
        self.assertEqual(self.entry('bad')['status'], 'done')

    def test_retry_drawings_tries_a_design_that_was_left_out(self):
        bad = design('bad')
        self.closers = {('bad', 1)}
        self.run_until_done(fake.data([bad]))
        self.closers = set()
        self.assertEqual(self.export(fake.data([bad]))['failed'], 1)
        self.assertEqual(self.export(fake.data([bad]), retry=True)['exported'], 1)
        self.assertEqual(self.export(fake.data([bad]))['up_to_date'], 1)

    def test_an_earlier_version_is_taken_after_the_others_then_left_out(self):
        a, b, c = design('a', 3), design('b', 3), design('c', 2)
        data = fake.data([a, b, c])
        self.closers = {('b', 2)}
        self.assertIsNone(self.export(data, cloud_versions='all'))
        self.assertEqual(self.opened[3:], [('a', 2), ('a', 1), ('b', 2)])
        self.assertIsNone(self.export(data, cloud_versions='all'))
        self.assertEqual(self.opened, [('b', 1), ('c', 1), ('b', 2)])
        counts = self.export(data, cloud_versions='all')
        self.assertEqual((self.opened, counts['failed'], counts['versions_up_to_date']), ([], 1, 4))
        self.assertEqual(self.saved(), {('a', 1), ('a', 2), ('a', 3), ('b', 1), ('b', 3), ('c', 1), ('c', 2)})
        self.assertIn('left out', self.entry('b', 2)['error'])

    def test_a_version_that_closed_fusion_as_the_current_one_is_known_among_the_earlier_ones(self):
        bad, good = design('bad'), design('good', 2)
        self.closers = {('bad', 1)}
        self.run_until_done(fake.data([bad, good]), cloud_versions='all')
        bad.versionNumber = 2
        fake.earlier(bad)
        counts = self.export(fake.data([bad, good]), cloud_versions='all')
        self.assertEqual((self.opened, counts['failed']), ([('bad', 2)], 1))
        self.closers = set()
        counts = self.export(fake.data([bad, good]), cloud_versions='all', retry=True)
        self.assertEqual((self.opened, counts['failed']), ([('bad', 1)], 0))
        self.assertEqual(self.entry('bad', 1)['status'], 'done')

    def test_a_design_moved_to_another_folder_or_project_keeps_its_mark(self):
        bad, good = design('bad'), design('good')
        self.closers = {('bad', 1)}
        self.assertIsNone(self.export(fake.data([bad, good])))
        data = fake.data([good])
        project = NS(id='project-2', name='Second', rootFolder=fake.folder(files=[bad]))
        data.dataHubs.items[0].dataProjects.items.insert(0, project)
        self.assertIsNone(self.export(data))
        self.assertEqual(self.opened, [('good', 1), ('bad', 1)])
        self.assertEqual(self.export(data)['failed'], 1)
        entry = self.entry('bad')
        self.assertEqual((entry['project'], entry['closed_fusion'], self.opened), ('Second', 2, []))

    def test_any_other_end_clears_the_note(self):
        def fails(file):
            file.open_error = 'Synthetic refusal'

        def runs(name, prepare=lambda file: None, **options):
            with self.subTest(end=name):
                Base.setUp(self)
                file = design('one')
                prepare(file)
                self.export(fake.data([file]), **options)
                again = Exporter(self.root, self.adapter)
                self.assertFalse([e for e in again.manifest['entries'] if e.get('closed_fusion')])
        runs('done')
        runs('failed', fails)
        runs('not a design', lambda file: setattr(file, 'design', False))
        runs('canceled', setup=lambda e: setattr(e, 'export_checked', self.raising(core.DesignCanceled())))
        # The disk is full: neither the journal nor the manifest can be written any more.
        full = OSError(errno.ENOSPC, 'No space left on device')

        def fill(exporter):
            def export_checked(*args):
                exporter.save = exporter.record = self.raising(full)
                raise full
            exporter.export_checked = export_checked
        runs('stopped: disk full', setup=fill)

        def broken(exporter):
            def export_design(*args):
                exporter.save = lambda: None
                raise RuntimeError('unexpected')
            exporter.export_design = export_design
        Base.setUp(self)
        with self.assertRaisesRegex(RuntimeError, 'unexpected'):
            self.export(fake.data([design('one')]), setup=broken)
        self.assertEqual(Exporter(self.root, self.adapter).manifest['entries'], [])

    @staticmethod
    def raising(error):
        def function(*args, **options):
            raise error
        return function

    def test_saved_files_stay_recorded_when_fusion_closes_in_a_second_export(self):
        one = design('one')
        self.export(fake.data([one]), step=False)
        before = self.on_disk()
        self.closers = {('one', 1)}
        self.assertIsNone(self.export(fake.data([one])))
        self.closers = set()
        self.assertEqual(self.export(fake.data([one]))['exported'], 1)
        self.assertEqual(self.on_disk(), self.recorded())
        self.assertTrue(before < self.on_disk())
        self.assertEqual(len(self.on_disk()), len(before) + 1)

    def test_one_small_write_for_each_opened_item(self):
        files = [design('d%d' % n, 2) for n in range(5)]
        writes = []
        real = os.fsync

        def fsync(number):
            writes.append(number)
            return real(number)

        def cost(**options):
            del writes[:]
            with patch.object(os, 'fsync', fsync), patch.object(core, 'SAVE_EVERY_ITEMS', 1000):
                self.export(fake.data(files), cloud_versions='all', **options)
            return len(writes)
        notes, sizes, note = [], [], Journal.note

        def noted(journal, entry):
            where = note(journal, entry)
            notes.append(entry['key'])
            sizes.append(os.stat(str(journal.path)).st_size - where)
            return where
        with patch.object(Journal, 'note', noted):
            total = cost()
            self.assertEqual((len(notes), len(self.opened)), (10, 10))
            self.assertLess(max(sizes), 1500)
            nothing = cost()
            self.assertEqual((len(notes), self.opened), (10, []))
        self.assertEqual(total - nothing, 2 * 10)  # the note, and the record there always was

    def test_status_and_report_of_a_design_that_was_left_out(self):
        self.closers = {('bad', 1)}
        self.export(fake.data([design('bad', name='Private name'), design('good')]))
        text, facts = self.status()
        self.assertEqual(facts['groups']['manifest']['failed'], 0)  # nobody has looked at the note yet
        _, counts = self.run_until_done(fake.data([design('bad', name='Private name'), design('good')]))
        text, facts = self.status()
        self.assertEqual(facts['groups']['designs']['failed'], 1)
        self.assertNotIn('Private', text)
        report.write(self.exporter, counts)
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        self.assertIn('left out', page)
        self.assertIn('--retry-drawings', page)
        self.assertEqual(checks.check_folder(self.root)['failed'], 1)


    def test_the_dialog_offers_to_retry_designs_that_were_left_out(self):
        from fusion_bulk_export import picker
        box, other = NS(name=None, isVisible=None, value=True), NS(isVisible=None, value=True)
        dialog = NS(output=str(self.root), retry_drawings_box=box, retry_electronics_box=other)
        data = fake.data([design('bad')])
        self.closers = {('bad', 1)}
        self.export(data)
        self.export(data)
        for name, visible in ((picker.RETRY_DRAWINGS, False), (picker.RETRY_DESIGNS, True)):
            picker.Picker.refresh_drawing_retry(dialog)
            self.assertEqual((box.name, box.isVisible, box.value, other.isVisible), (name, visible, False, False))
            self.export(data)  # takes up the note the closed run left


class LimitTests(Base):
    """3. Repeats of something already saved do not use up a limit."""
    def test_designs_without_a_step_do_not_keep_the_others_waiting(self):
        for recent_first in (False, True):
            with self.subTest(recent_first=recent_first):
                Base.setUp(self)
                files = [design('d%d' % n, day=9 - n) for n in range(4)]
                self.no_step = {('d0', 1), ('d1', 1)}
                data = fake.data(files)
                self.export(data, limit=2, recent_first=recent_first)
                self.assertEqual(self.saved(), {('d0', 1), ('d1', 1)})
                self.export(data, limit=2, recent_first=recent_first)
                self.assertEqual(self.saved(), {(f.id, 1) for f in files})
                counts = self.export(data, limit=2, recent_first=recent_first)  # only repeats left: it ends
                self.assertEqual((counts['exported'], counts['up_to_date']), (2, 2))
                self.assertNotIn('limit_reached', self.manifest['runs'][-1])
                self.no_step = set()
                self.export(data, limit=1, recent_first=recent_first)
                counts = self.export(data, limit=1, recent_first=recent_first)
                self.assertEqual((self.opened, counts['up_to_date']), ([], 4))

    def test_the_same_among_earlier_versions(self):
        a, b = design('a', 3), design('b', 3)
        self.no_step = {('a', 1), ('a', 2)}
        for _ in range(3):
            self.export(fake.data([a, b]), limit=2, cloud_versions='all')
        self.assertEqual(self.saved(), {(n, v) for n in 'ab' for v in (1, 2, 3)})

    def test_a_new_version_counts(self):
        files = [design('d%d' % n) for n in range(3)]
        self.export(fake.data(files))
        for file in files:
            file.versionNumber = 2
        self.assertEqual(self.export(fake.data(files), limit=2)['exported'], 2)
        self.assertTrue(self.manifest['runs'][-1]['limit_reached'])


class LostItemTests(Base):
    """4. Items that could be read when listed, but not a moment later."""
    def account(self, shaky, good, recent_first):
        files = []
        for n in range(shaky):
            file = moody('Shaky %d' % n, 's%d' % n, *FACTS, version=1)
            file.after, file.dateModified = 2 if recent_first else 1, BASE + 90 * 86400
            files.append(file)
        return files + [design('g%d' % n) for n in range(good)]

    def again(self, files):
        for file in files:
            file.__dict__['reads'] = None

    def test_the_next_run_goes_past_them(self):
        for recent_first in (False, True):
            with self.subTest(recent_first=recent_first):
                Base.setUp(self)
                files = self.account(6, 3, recent_first)
                self.export(fake.data(files), recent_first=recent_first)
                self.assertEqual((self.exporter.run_info['stopped_code'], self.saved()), ('failing', set()))
                self.assertEqual(len(self.manifest['runs'][-1]['lost_items']), 5)
                for _ in range(2):
                    self.again(files)
                    self.export(fake.data(files), recent_first=recent_first)
                    self.assertIsNone(self.exporter.run_info['stopped_code'])
                    self.assertEqual(self.saved(), {('g0', 1), ('g1', 1), ('g2', 1)})
                    self.assertEqual(self.manifest['runs'][-1]['discovery_errors'][0]['items'], 6)
                # Only the last run keeps the list, and an item that can be read leaves it.
                self.assertEqual([len(run.get('lost_items', ())) for run in self.manifest['runs']], [0, 0, 6])
                for file in files[:6]:
                    file.bad = ()
                self.export(fake.data(files), recent_first=recent_first)
                self.assertNotIn('lost_items', self.manifest['runs'][-1])
                self.assertEqual(len(self.saved()), 9)

    def test_signed_out_partway_stops_after_five_in_each_run(self):
        files = [design('g0')] + self.account(20, 1, False)
        for number in range(3):
            self.again(files)
            self.export(fake.data(files))
            self.assertEqual(self.exporter.run_info['stopped_code'], 'failing')
            self.assertEqual(self.manifest['runs'][-1]['discovery_errors'][0]['items'], 5 * (number + 1))

    def test_a_run_that_does_not_come_to_them_remembers_them(self):
        files = self.account(5, 1, False)
        self.export(fake.data(files))
        self.again(files)
        self.export(fake.data(files), cancelled=lambda: True)
        self.assertEqual(len(self.manifest['runs'][-1]['lost_items']), 5)
        self.again(files)
        self.export(fake.data(files))
        self.assertEqual(self.saved(), {('g0', 1)})


class EarlierVersionTests(Base):
    """1, 5, and the count of designs whose earlier versions could not be listed."""
    def test_one_unreadable_version_leaves_out_only_itself(self):
        file = design('a', 5)
        bad = moody('A', 'a', 'versionNumber', version=2)
        file.earlier_versions[1] = bad
        self.export(fake.data([file]), cloud_versions='all')
        self.assertEqual(self.saved(), {('a', v) for v in (1, 3, 4, 5)})
        self.assertEqual(self.exporter.run_info['versions_unlisted'], 1)
        bad.bad = ()
        self.export(fake.data([file]), cloud_versions='all')
        self.assertEqual(self.opened, [('a', 2)])
        self.assertNotIn('versions_unlisted', self.exporter.run_info)

    def test_a_version_the_list_cannot_hand_out_leaves_out_only_itself(self):
        class Holed(fake.Collection):
            def item(self, index):
                if index == 2:
                    raise RuntimeError('3 : no such item')
                return super().item(index)

        class Listed(fake.File):
            versions = property(lambda self: Holed(self, *self.earlier_versions))
        file = design('a', 4, kind=Listed)
        self.export(fake.data([file]), cloud_versions='all')
        self.assertEqual(self.saved(), {('a', v) for v in (1, 3, 4)})
        self.assertEqual(self.exporter.run_info['versions_unlisted'], 1)

    def test_a_version_that_could_not_be_moved_is_not_exported_again(self):
        file = design('a')
        self.export(fake.data([file]))
        file.versionNumber = 2
        fake.earlier(file)
        real = os.replace

        def refuse(source, target):
            if core.OLDER_FOLDER in str(target):
                raise PermissionError(errno.EACCES, 'in use')
            return real(source, target)
        with patch.object(os, 'replace', refuse):
            counts = self.export(fake.data([file]), cloud_versions='all')
        self.assertEqual((self.opened, counts['versions_up_to_date']), ([('a', 2)], 1))
        self.export(fake.data([file]), cloud_versions='all')
        self.assertEqual(self.opened, [])
        self.assertEqual(self.on_disk(), self.recorded() & self.on_disk())
        self.assertEqual(sum(' v1' in path and path.endswith('.f3d') for path in self.on_disk()), 1)

    def test_status_json_and_a_finished_job_say_that_versions_are_missing(self):
        file = design('a', 3)
        file.versions_error = 'offline'
        counts = self.export(fake.data([file]), cloud_versions='all')
        text, facts = self.status()
        self.assertEqual(facts['versions_unlisted'], 1)
        self.assertIn('Earlier versions of 1 design could not be listed', text)
        message = Service.done_message(counts, dict(versions_unlisted=1))
        self.assertIn('Earlier versions of 1 design could not be listed', message)
        file.versions_error = None
        self.export(fake.data([file]), cloud_versions='all')
        self.assertNotIn('versions_unlisted', self.status()[1])
        self.assertNotIn('could not be listed', Service.done_message(counts, {}))


class KeptFileTests(Base):
    """6 and 7. Files that are in the folder and unchanged stay recorded."""
    def assert_all_recorded(self):
        self.assertEqual(self.on_disk(), self.recorded())

    def test_turning_step_off_after_a_step_only_export_keeps_the_step(self):
        file = design('a')
        self.export(fake.data([file]), archive=False)
        step = {p for p in self.on_disk() if p.endswith('.step')}
        self.export(fake.data([file]), step=False)
        self.assert_all_recorded()
        self.export(fake.data([file]))
        self.assert_all_recorded()
        self.assertEqual({p for p in self.on_disk() if p.endswith('.step')}, step)
        self.assertEqual(self.export(fake.data([file]))['up_to_date'], 1)

    def test_a_failed_design_keeps_its_files_and_picture(self):
        file = design('a')
        self.export(fake.data([file]), step=False)
        first = self.on_disk()
        self.assertTrue(any(path.endswith('.png') for path in first))
        file.open_error = 'Synthetic refusal'
        for _ in range(2):  # also when the attempt before failed
            self.assertEqual(self.export(fake.data([file]))['failed'], 1)
            self.assertEqual((self.entry('a')['status'], self.recorded()), ('failed', first))
        file.open_error = None
        self.export(fake.data([file]))
        self.assert_all_recorded()
        self.assertEqual(len(self.on_disk()), len(first) + 1)

    def test_a_changed_or_missing_file_is_not_recorded_by_a_failed_attempt(self):
        file = design('a')
        self.export(fake.data([file]))
        archive, step = (next(self.root / p for p in self.on_disk() if p.endswith(end)) for end in ('.f3d', '.step'))
        archive.write_bytes(b'changed by the person')
        file.open_error = 'Synthetic refusal'
        self.export(fake.data([file]))
        self.assertEqual([info['path'] for info in self.entry('a')['files']], [step.relative_to(self.root).as_posix()])
        step.unlink()
        self.export(fake.data([file]))
        self.assertEqual(self.entry('a')['files'], [])

    def test_the_kept_files_of_a_failed_design_follow_the_older_versions_choice(self):
        file = design('a')
        self.export(fake.data([file]), step=False)
        file.open_error = 'Synthetic refusal'
        self.export(fake.data([file]))
        file.versionNumber, file.open_error = 2, None
        self.export(fake.data([file]))
        self.assert_all_recorded()
        self.assertEqual(self.entry('a', 1)['status'], 'moved')
        self.assertTrue(all(path.startswith(core.OLDER_FOLDER) for path in self.on_disk() if ' v1' in path))

    def test_a_failed_drawing_keeps_its_files(self):
        file = fake.File('Sheet', 'sheet', extension='f2d')

        def options(*formats, **more):
            def setup(exporter):
                exporter.drawings = more.get('on', True)
                exporter.drawing_formats = list(formats)
            return setup
        self.export(fake.data([file]), setup=options('pdf'))
        first = self.on_disk()
        self.assertTrue(first)

        def check(name, setup, status):
            with self.subTest(end=name):
                self.export(fake.data([file]), setup=setup)
                self.assertEqual((self.entry('sheet')['status'], self.recorded()), (status, first))

        def broken(exporter):
            options('pdf', 'dxf')(exporter)
            exporter.destination = ClosedFusionTests.raising(RuntimeError('no name'))
        check('before it opens', broken, 'failed')
        check('switched off', options('pdf', 'dxf', on=False), 'skipped')
        with patch.object(self.adapter, 'export_drawing', ClosedFusionTests.raising(RuntimeError('refused'))):
            check('refused', options('pdf', 'dxf'), 'failed')
        with patch.object(self.adapter, 'export_drawing',
                          ClosedFusionTests.raising(core.OpenInFusion('close it'))):
            check('open in Fusion', options('pdf', 'dxf'), 'skipped')
        with patch.object(self.adapter, 'export_drawing', lambda *args: self.close_fusion()):
            self.assertIsNone(self.export(fake.data([file]), setup=options('pdf', 'dxf')))
        check('Fusion closed', options('pdf', 'dxf'), 'crashed')

    def test_a_failed_electronics_file_keeps_its_files(self):
        file = fake.File('Board', 'board', extension='fbrd')
        written = []

        def export_electronics(data_file, stem, formats, cancelled):
            written.append(formats)
            path = Path(str(stem) + '.brd')
            path.write_bytes(b'board')
            self.adapter.details = {}
            return [str(path)]

        def setup(exporter):
            exporter.electronics = True
        with patch.object(self.adapter, 'export_electronics', export_electronics):
            self.export(fake.data([file]), setup=setup)
        first = self.recorded()
        self.assertTrue(first)

        def broken(exporter):
            exporter.electronics = True
            exporter.destination = ClosedFusionTests.raising(RuntimeError('no name'))
        self.export(fake.data([file]), setup=broken)
        self.assertEqual((self.entry('board')['status'], self.recorded()), ('failed', first))
        with patch.object(self.adapter, 'export_electronics', lambda *args: self.close_fusion()):
            self.assertIsNone(self.export(fake.data([file]), setup=setup))
        self.export(fake.data([file]), setup=setup)
        self.assertEqual((self.entry('board')['status'], self.recorded()), ('crashed', first))

    def test_another_file_that_is_back_when_the_download_fails_stays_recorded(self):
        file = fake.File('Note', 'note', extension='pdf')
        self.export(fake.data([file]))
        first = self.recorded()
        path, aside = self.root / min(first), self.root.parent / 'aside'
        for error in (core.NotSaved('refused'), RuntimeError('offline')):
            with self.subTest(error=type(error).__name__):
                os.replace(str(path), str(aside))  # the folder's sync program took it away for a moment

                def download(data_file, target, *rest):
                    os.replace(str(aside), str(path))
                    raise error
                with patch.object(self.adapter, 'download', download):
                    self.assertEqual(self.export(fake.data([file]))['skipped'], 1)
                self.assertEqual((self.entry('note')['status'], self.recorded()), ('skipped', first))
        self.export(fake.data([file]))
        self.assertEqual((self.on_disk(), self.recorded()), (first, first))


if __name__ == '__main__':
    unittest.main()
