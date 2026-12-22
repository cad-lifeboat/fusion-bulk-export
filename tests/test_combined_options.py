"""Newest designs first and earlier versions together, in an account that also holds a design Fusion
is still uploading and an item it cannot read."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.fusion_time import use_virtual_time
from tests.status_schema import validate as validate_status
from tests.test_launcher import launcher
from tests.test_manifest_schema import validate
from tests.test_unfinished_uploads import LOCAL, OTHER, URN, CoreTime
from tests.test_unreadable_item import Moody, moody
from fusion_bulk_export import core, report
from fusion_bulk_export.command import bar, describe
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter

DOCS = Path(__file__).resolve().parents[1] / 'docs'
BASE = 1700000000
OLD, MIDDLE, NEW = ('old', 3), ('middle', 1), ('new', 2)
CURRENT = [NEW, MIDDLE, OLD]  # newest first
EARLIER = [('new', 1), ('old', 2), ('old', 1)]  # in the order of their designs, newest version first


def design(identity, version, day, kind=fake.File):
    file = kind(identity.title(), identity, version=version)
    file.dateModified = BASE + day * 86400
    fake.earlier(file)
    return file


class CombinedTests(unittest.TestCase):
    def setUp(self):
        use_virtual_time(self)
        temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.documents = fake.Documents()
        self.adapter = FusionAdapter(NS(documents=self.documents))
        self.opened = []  # (id, version) in the order Fusion was asked to open them
        real = self.documents.open

        def opening(file, visible):
            self.opened.append((file.id, file.versionNumber))
            return real(file, visible)
        self.documents.open = opening
        self.slept, self.on_sleep = 0, None

        def sleep(seconds):
            self.slept += seconds
            if self.on_sleep:
                self.on_sleep()
        pause = patch.object(core, 'time', CoreTime(sleep=sleep))
        pause.start()
        self.addCleanup(pause.stop)
        # Usual order: old, middle (a folder down), new.
        self.old, self.middle, self.new = design(*OLD, 1), design(*MIDDLE, 5), design(*NEW, 9)
        self.uploading = design(LOCAL, 2, 10)
        self.uploading.name = 'Uploading'
        self.unreadable = moody('Unreadable', 'unreadable', 'versionNumber', version=2)
        self.note = fake.File('Note', 'note', extension='pdf')
        self.data = fake.data([self.note, self.old, self.unreadable],
                              [fake.folder('A', [self.middle, self.uploading]), fake.folder('B', [self.new])])

    def export(self, **options):
        self.opened.clear()
        self.states = []
        exporter = Exporter(self.root, self.adapter)
        exporter.recent_first = True
        watch = options.pop('watch', None)

        def progress(state):
            self.states.append(state)
            describe(state)  # every state can be shown
            maximum, value = bar(state)
            self.assertLessEqual(value, maximum)
            if watch:
                watch(state)
        options.setdefault('cloud_versions', 'all')
        counts = exporter.run(self.data, progress=progress, **options)
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        schema = json.loads((DOCS / 'manifest-schema.json').read_text(encoding='utf-8'))
        validate(self.manifest, schema, schema)
        self.exporter = exporter
        return counts

    def saved(self, kind):
        return {(e['id'], e['version']) for e in self.manifest['entries'] if e['kind'] == kind and e['status'] == 'done'}

    def assert_left_out(self):
        """The upload and the unreadable item are counted once each, and no local path is recorded."""
        run = self.manifest['runs'][-1]
        self.assertEqual(run['unfinished_uploads'], 1)
        self.assertEqual([(p['path'], p['items']) for p in run['discovery_errors']], [(['Hub', 'Project'], 1)])
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'Synthetic Person', path.read_bytes(), path.name)

    def test_a_design_saved_during_the_progress_report_waits_for_its_upload(self):
        from tests import test_assemblies
        test_assemblies.ExportTests.setUp(self)
        file, lasting = fake.File('A', 'urn:a', version=3), 'urn:a'
        data = fake.data([file])

        def progress(state):
            if state['phase'] == 'design':
                file.id, file.versionNumber = '/Users/someone/cache/A.f3d', 4
        exporter, counts = test_assemblies.ExportTests.run_export(self, data, progress=progress)
        self.assertEqual((counts['exported'], exporter.manifest['entries']), (0, []))
        self.assertEqual(exporter.run_info['unfinished_uploads'], 1)
        file.id = lasting
        exporter, counts = test_assemblies.ExportTests.run_export(self, data)
        self.assertEqual([(e['id'], e['version']) for e in exporter.manifest['entries']], [(lasting, 4)])

    def test_current_versions_newest_first_then_the_earlier_ones_and_a_rerun_exports_nothing(self):
        counts = self.export()
        self.assertEqual(self.opened, CURRENT + EARLIER)
        self.assertEqual((counts['exported'], counts['versions'], counts['files'], counts['failed']), (3, 3, 1, 0))
        self.assertEqual((self.saved('design'), self.saved('version')), (set(CURRENT), set(EARLIER)))
        self.assert_left_out()
        self.assertLessEqual(self.slept, core.UPLOAD_WAIT_SECONDS)
        self.assertNotIn('versions_unlisted', self.exporter.run_info)
        shown = [describe(state).split('\n')[0] for state in self.states if state['phase'] in ('design', 'version')]
        self.assertEqual(shown[0], 'Newest first, design 1 of 3: New')
        self.assertIn('Earlier versions, design 2 of 2: Old v2', shown)
        report.write(self.exporter, counts)
        facts = {}
        text = '\n'.join(launcher.summary(self.root, facts))
        validate_status(facts)
        self.assertEqual((facts['unreadable_items'], facts['unfinished_uploads'], facts['counts']['versions']), (1, 1, 3))
        self.assertIn('Unreadable items: 1', text)
        self.assertIn('still being uploaded by Fusion', text)
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        for words in ('1 item could not be read and was left out.', 'still being uploaded by Fusion',
                      '3 earlier versions saved'):
            self.assertIn(words, page)

        counts = self.export()
        self.assertEqual(self.opened, [])
        self.assertEqual((counts['exported'], counts['up_to_date'], counts['versions_up_to_date'], counts['files_up_to_date']),
                         (0, 3, 3, 1))
        self.assertNotIn('versions', counts)
        self.assert_left_out()

    def test_what_was_left_out_comes_with_its_earlier_versions_once_it_can_be_had(self):
        self.export()
        self.unreadable.bad = ()
        fake.earlier(self.unreadable)
        self.uploading.id = URN
        fake.earlier(self.uploading)
        counts = self.export()
        self.assertEqual(self.opened, [(URN, 2), ('unreadable', 2), (URN, 1), ('unreadable', 1)])
        self.assertEqual((counts['exported'], counts['versions']), (2, 2))
        run = self.manifest['runs'][-1]
        self.assertEqual((run['discovery_errors'], run.get('unfinished_uploads')), ([], None))

    def test_the_folder_is_listed_again_until_the_upload_has_its_lasting_id(self):
        def finish():
            if self.slept >= 7:
                self.uploading.id = URN
                fake.earlier(self.uploading)
        self.on_sleep = finish
        self.export()
        self.assertEqual(self.opened, [(URN, 2)] + CURRENT + [(URN, 1)] + EARLIER)
        self.assertNotIn('unfinished_uploads', self.manifest['runs'][-1])

    def test_an_item_that_turns_unreadable_while_the_folder_is_listed_again_counts_once(self):
        shaky = moody('Shaky', 'shaky', version=1)
        self.data = fake.data([self.uploading, self.unreadable, shaky, self.new])

        def turn():
            shaky.bad = ('name',)
        self.on_sleep = turn
        self.export()
        self.assertEqual(self.opened, [NEW, ('new', 1)])
        self.assertEqual(self.manifest['runs'][-1]['discovery_errors'][0]['items'], 2)

    def test_a_design_saved_again_after_the_listing_never_records_its_local_path(self):
        def again(state):
            if state['phase'] == 'design':
                self.old.id = OTHER
        self.export(watch=again)
        self.assertEqual(self.opened, [NEW, MIDDLE, ('new', 1)])
        self.assertEqual(self.manifest['runs'][-1]['unfinished_uploads'], 2)
        self.assertNotIn(b'Synthetic Person', (self.root / 'manifest.json').read_bytes())

    def test_cancel_at_each_stage_then_resume(self):
        def at(phase, item=None):
            return lambda state: state['phase'] == phase and (item is None or state['id'] == item)
        done = []
        for name, stage in (('listing', at('listing')), ('current', at('design', 'middle')),
                            ('earlier', at('version', 'old'))):
            with self.subTest(stage=name):
                stop = []
                counts = self.export(cancelled=lambda: bool(stop),
                                     watch=lambda state: stop.append(1) if stage(state) else None)
                self.assertTrue(self.manifest['runs'][-1]['canceled'])
                self.assertEqual(counts['failed'], 0)
                done += self.opened
        self.assertEqual(done, [NEW, MIDDLE, OLD, ('new', 1)])
        self.export()
        self.assertEqual(self.opened, EARLIER[1:])
        self.assertFalse(self.manifest['runs'][-1]['canceled'])
        self.assert_left_out()
        self.export()
        self.assertEqual(self.opened, [])

    def test_stop_while_waiting_for_the_upload(self):
        self.export(cancelled=lambda: self.slept >= 2)
        self.assertEqual((self.opened, self.manifest['entries']), ([], []))
        self.assertTrue(self.manifest['runs'][-1]['canceled'])
        self.assertLess(self.slept, 3)

    def test_a_limit_takes_the_newest_then_the_earlier_ones_and_ends_with_nothing_left(self):
        runs = []
        for _ in range(4):
            self.export(limit=2)
            runs.append((list(self.opened), self.manifest['runs'][-1].get('limit_reached', False)))
        self.assertEqual(runs, [([NEW, MIDDLE], True),            # no earlier version before every current one
                                ([OLD, ('new', 1)], True),
                                ([('old', 2), ('old', 1)], False),
                                ([], False)])
        self.assertEqual((self.saved('design'), self.saved('version')), (set(CURRENT), set(EARLIER)))

    def test_a_design_unreadable_by_the_second_pass_is_counted_and_the_rest_goes_on(self):
        self.new = design(*NEW, 9, kind=Moody)
        self.data = fake.data([self.uploading, self.old, self.new])

        def lose(state):
            if state['phase'] == 'version':
                self.new.bad = ('name', 'id', 'versionNumber', 'versions', 'dateModified')
        self.export(watch=lose)
        self.assertEqual(self.opened, [NEW, OLD, ('old', 2), ('old', 1)])
        self.assertEqual(self.manifest['runs'][-1]['versions_unlisted'], 1)
        self.assertNotIn('error', self.manifest['runs'][-1])
        # With all its earlier versions there, nothing needs to be asked of a design that is gone.
        self.new.bad = ()
        self.export()
        self.export(watch=lose)
        self.assertEqual(self.opened, [])
        self.assertNotIn('versions_unlisted', self.manifest['runs'][-1])


if __name__ == '__main__':
    unittest.main()
