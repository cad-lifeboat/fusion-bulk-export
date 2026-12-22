"""Earlier versions still in the account (cloud_versions): exported after every current version, into
the Older versions folder, as entries of their own kind that nothing else moves or deletes."""
import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.test_manifest_schema import ROOT, validate
from fusion_bulk_export import checks, core, jobs, report
from fusion_bulk_export.core import Exporter

fake.install()
from fusion_bulk_export import autorun, command  # noqa: E402
from fusion_bulk_export.fusion import FusionAdapter  # noqa: E402
from scripts import autorun as launcher  # noqa: E402

FOLDER = 'Older versions/Hub/Project/'


class Base(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.documents = fake.Documents()
        self.adapter = FusionAdapter(NS(documents=self.documents))
        self.opened = []  # (id, version) in the order Fusion was asked to open them
        real = self.documents.open

        def opening(file, visible):
            self.opened.append((file.id, file.versionNumber))
            return real(file, visible)
        self.documents.open = opening
        self.part = fake.File('Part', 'part', version=4)
        self.past = fake.earlier(self.part)
        self.files = [self.part]
        self.folders = []

    def run_export(self, cloud_versions='all', **kwargs):
        self.opened.clear()
        self.exporter = Exporter(self.root, self.adapter)
        for name in ('drawings',):
            setattr(self.exporter, name, kwargs.pop(name, False))
        self.counts = self.exporter.run(fake.data(self.files, self.folders), cloud_versions=cloud_versions, **kwargs)
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        return self.counts

    def older(self):
        top = self.root / 'Older versions'
        return sorted(p.relative_to(self.root).as_posix() for p in top.rglob('*') if p.is_file())

    def versions(self, status='done'):
        return {(e['id'], e['version']): e for e in self.manifest['entries']
                if e['kind'] == 'version' and e['status'] == status}

    def status(self):
        report.write(self.exporter, self.counts)
        facts = {}
        lines = launcher.summary(self.root, facts)
        from tests.status_schema import validate as validate_status
        validate_status(facts)
        return '\n'.join(lines), facts


class OffTests(Base):
    def test_off_by_default_and_the_folder_is_as_before(self):
        self.exporter = Exporter(self.root, self.adapter)
        counts = self.exporter.run(fake.data(self.files))
        self.assertEqual(self.part.versions_read, 0)
        self.assertEqual(self.opened, [('part', 4)])
        self.assertFalse(any('version' in key for key in counts))
        self.assertFalse(any('cloud' in key or 'unlisted' in key for key in self.exporter.run_info))
        self.assertEqual([e['kind'] for e in self.exporter.manifest['entries']], ['design'])
        self.assertFalse((self.root / 'Older versions').exists())

    def test_an_invalid_choice_is_off(self):
        for value in (None, True, False, -1, 1.5, 'some', [], 0):
            with self.subTest(value=value):
                self.assertEqual(core.cloud_versions_choice(value), 0)
                self.assertIs(type(core.cloud_versions_choice(value)), int)


class ExportTests(Base):
    def test_all_versions_newest_first_beside_the_same_path(self):
        self.files, self.folders = [], [fake.folder('Arm', files=[self.part])]
        counts = self.run_export()
        self.assertEqual(self.opened, [('part', 4), ('part', 3), ('part', 2), ('part', 1)])
        self.assertEqual(self.older(), [FOLDER + 'Arm/Part v%d.%s' % (n, e) for n in (1, 2, 3) for e in ('f3d', 'step')])
        self.assertEqual((counts['exported'], counts['versions'], counts['failed']), (1, 3, 0))
        entry = self.versions()['part', 2]
        self.assertEqual((entry['name'], entry['path'], entry['date']), ('Part', ['Arm'], 1600000002))
        self.assertNotIn('thumbnail', entry)
        self.assertEqual(int((self.root / FOLDER / 'Arm/Part v2.f3d').stat().st_mtime), 1600000002)

    def test_a_number_takes_the_newest_before_the_current_one(self):
        self.run_export(2)
        self.assertEqual(sorted(self.versions()), [('part', 2), ('part', 3)])
        # Deleted versions leave gaps: N counts what is there.
        self.part.versionNumber, other = 9, fake.File('Gaps', 'gaps', version=9)
        fake.earlier(other, 2, 5, 7)
        self.files = [other]
        self.run_export(2)
        self.assertEqual(self.opened, [('gaps', 9), ('gaps', 7), ('gaps', 5)])

    def test_step_only_when_step_is_on_and_no_other_format(self):
        self.run_export(1, step=False, design_formats=['stl'])
        self.assertEqual(self.older(), [FOLDER + 'Part v3.f3d'])
        self.assertEqual(self.versions()['part', 3]['step'], 'off')
        self.assertEqual(self.exporter.design_formats, ['stl'])
        self.run_export(1)  # STEP wanted now: added beside the archive already there
        self.assertEqual(self.older(), [FOLDER + 'Part v3.f3d', FOLDER + 'Part v3.step'])
        self.assertEqual(len(self.versions()), 1)

    def test_step_only_job(self):
        self.run_export(1, archive=False)
        self.assertEqual(self.older(), [FOLDER + 'Part v3.step'])

    def test_a_rerun_opens_and_lists_nothing(self):
        self.run_export()
        self.part.versions_read = 0
        counts = self.run_export()
        self.assertEqual((self.opened, self.part.versions_read), ([], 0))
        self.assertEqual((counts['versions_up_to_date'], counts.get('versions', 0)), (3, 0))
        (self.root / FOLDER / 'Part v2.f3d').unlink()
        self.run_export()
        self.assertEqual(self.opened, [('part', 2)])
        self.assertEqual(len(self.older()), 6)

    def test_a_version_wrongly_opened_is_never_saved_under_its_number(self):
        real = self.documents.open
        self.documents.open = lambda file, visible: real(self.part if file.versionNumber == 2 else file, visible)
        self.run_export()
        self.assertIn('another version', self.versions('failed')['part', 2]['error'])
        self.assertFalse((self.root / FOLDER / 'Part v2.f3d').exists())
        self.assertEqual(sorted(self.versions()), [('part', 1), ('part', 3)])
        self.assertEqual(self.documents.count, 0)

    def test_a_shortened_path_when_the_older_folder_makes_it_too_long(self):
        real = core.too_long
        with patch.object(core, 'too_long', lambda path, platform: 'Older versions' in path and '~' not in path
                          or real(path, platform)):
            self.run_export(1)
        self.assertEqual(len(self.older()), 2)
        self.assertIn('~', self.older()[0])
        self.assertTrue(self.older()[0].endswith(' v3.f3d'))

    def test_links_are_read_per_version(self):
        self.part.childReferences = fake.Collection(fake.File('New child', 'new'))
        self.past[3].childReferences = fake.Collection(fake.File('Old child', 'old'))
        self.run_export(1)
        self.assertIn('old', self.adapter.shown_links)


class OrderTests(Base):
    def setUp(self):
        super().setUp()
        self.other = fake.File('Other', 'other', version=3)
        fake.earlier(self.other)
        self.drawing_data = [self.part, fake.File('Notes', 'notes', extension='pdf')]
        self.files, self.folders = self.drawing_data, [fake.folder('Deep', files=[self.other])]

    def test_every_current_version_comes_first(self):
        self.run_export()
        self.assertEqual(self.opened[:2], [('part', 4), ('other', 3)])
        self.assertEqual(self.opened[2:], [('part', 3), ('part', 2), ('part', 1), ('other', 2), ('other', 1)])

    def test_a_design_that_failed_before_is_still_before_the_earlier_versions(self):
        self.part.open_error = 'Synthetic refusal'
        self.run_export(0)
        self.part.open_error = None
        self.run_export()
        self.assertEqual(self.opened[0], ('part', 4))
        self.assertEqual(len(self.versions()), 5)

    def test_a_run_cut_off_among_the_current_versions_opens_no_earlier_one(self):
        cases = dict(canceled=dict(cancelled=lambda: len(self.opened) >= 1), limit=dict(limit=1))
        for name, kwargs in cases.items():
            with self.subTest(name):
                self.root = Path(tempfile.mkdtemp(dir=self.temp.name)).resolve()
                self.run_export(**kwargs)
                self.assertEqual(self.opened, [('part', 4)])
                self.assertEqual(self.part.versions_read, 0)

    def test_a_run_that_stopped_by_itself_opens_no_earlier_one(self):
        with patch.object(Exporter, 'trouble', lambda self, error: core.Trouble('disk_full', 'The disk is full.')):
            self.part.open_error = 'No space'
            self.run_export()
        self.assertEqual({version for _, version in self.opened}, {4})
        self.assertEqual(self.exporter.run_info['stopped_code'], 'disk_full')

    def test_canceled_among_the_earlier_versions_then_carried_on(self):
        self.run_export(cancelled=lambda: len(self.opened) >= 4)
        self.assertEqual(len(self.opened), 4)
        self.assertTrue(self.exporter.run_info['canceled'])
        self.assertEqual(self.counts['exported'], 2)
        done = len(self.versions())
        self.run_export()
        self.assertEqual(len(self.opened), 5 - done)
        self.assertEqual(len(self.versions()), 5)

    def test_versions_count_toward_the_limit(self):
        self.run_export(limit=4)
        self.assertEqual(self.opened, [('part', 4), ('other', 3), ('part', 3), ('part', 2)])
        self.assertTrue(self.exporter.run_info['limit_reached'])

    def test_the_bundles_of_the_current_versions_are_built_before_the_earlier_ones(self):
        self.part.childReferences = fake.Collection(self.other)
        self.part.hasChildReferences = True
        seen = []

        def progress(state):
            if state['phase'] in ('f3z', 'version'):
                seen.append(state['phase'])
        self.run_export(f3z_bundles=True, progress=progress)
        self.assertEqual(seen[0], 'f3z')
        self.assertEqual(seen.count('f3z'), 1)
        self.assertTrue(self.root.joinpath('Hub/Project/Part v4.f3z').is_file())

    def test_a_memory_stop_ends_the_run_between_versions(self):
        real, calls = core.MemoryGuard.check, []

        def check(guard, start, sample):
            calls.append(1)
            real(guard, start, sample)
            return 'high' if len(calls) == 4 else None
        with patch.object(core.MemoryGuard, 'check', check):
            exporter = Exporter(self.root, self.adapter)
            exporter.memory_sampler = lambda: dict(rss=1 << 30, available=8 << 30, total=16 << 30)
            exporter.run(fake.data(self.files, self.folders), cloud_versions='all')
        self.assertEqual(exporter.run_info['stopped_code'], 'memory')
        self.assertLess(exporter.run_info['counts']['versions'], 5)
        # An earlier version is work done, as a design is, for --restart-fusion's rule.
        self.assertEqual(launcher.done_designs(self.root), 2 + exporter.run_info['counts']['versions'])


class FailureTests(Base):
    def test_versions_that_fail_never_stop_the_rest(self):
        self.part = fake.File('Part', 'part', version=12)
        self.past = fake.earlier(self.part)
        self.files = [self.part]
        for number in range(3, 12):  # more in a row than stop a run at the current versions
            self.past[number].open_error = 'Synthetic refusal'
        self.assertGreater(9, core.FAILURES_IN_A_ROW)
        counts = self.run_export()
        self.assertEqual((counts['failed'], counts['versions']), (9, 2))
        self.assertIsNone(self.exporter.run_info['stopped_code'])
        self.assertEqual(self.versions('failed')['part', 5]['error'], 'Synthetic refusal')
        for number in range(3, 12):
            self.past[number].open_error = None
        counts = self.run_export()
        self.assertEqual((counts['failed'], counts['versions'], counts['versions_up_to_date']), (0, 9, 2))
        self.assertEqual(len(self.manifest['entries']), 12)

    def test_versions_that_cannot_be_listed_are_counted_and_the_rest_goes_on(self):
        other = fake.File('Other', 'other', version=2)
        fake.earlier(other)
        self.files = [self.part, other]
        self.part.versions_error = 'Synthetic listing failure'
        self.run_export()
        self.assertEqual(sorted(self.versions()), [('other', 1)])
        self.assertEqual(self.exporter.run_info['versions_unlisted'], 1)
        self.assertIn('The earlier versions of 1 design could not be listed', self.status()[0])
        self.part.versions_error = None
        self.run_export()
        self.assertEqual(len(self.versions()), 4)

    def test_an_empty_list_is_counted_not_silent(self):
        with patch.object(fake.File, 'versions', fake.Collection()):
            self.run_export()
        self.assertEqual(self.exporter.run_info['versions_unlisted'], 1)
        self.assertEqual(self.versions(), {})

    def test_a_design_that_cannot_be_read_any_more_does_not_end_the_run(self):
        class Gone(fake.File):
            gone = False

            def __getattribute__(self, name):
                if name in ('name', 'id', 'versionNumber', 'versions') and type(self).gone:
                    raise RuntimeError('Synthetic: no longer there')
                return super().__getattribute__(name)
        first, other = Gone('Gone', 'gone', version=2), fake.File('Other', 'other', version=2)
        fake.earlier(first)
        fake.earlier(other)
        self.files = [first, other]
        real = Exporter.export_cloud_versions

        def second_pass(exporter, *args):
            Gone.gone = True
            return real(exporter, *args)
        with patch.object(Exporter, 'export_cloud_versions', second_pass):
            self.run_export()
        self.assertEqual(sorted(self.versions()), [('other', 1)])
        self.assertEqual(self.exporter.run_info['versions_unlisted'], 1)

    def test_on_windows_a_deep_folder_stays_short_enough_for_explorer(self):
        root = Path('C:/FusionExport')
        folders = ['Assembly group with a long name %d' % n for n in range(6)]
        exporter = Exporter(self.root, self.adapter)
        exporter.platform = 'win32'
        node = NS(id='p', name='Project')
        with patch.object(core, 'long_path', str):
            stem = exporter.version_destination((NS(id='h', name='Hub'), node, folders, self.part,
                                                 dict(facts=core.FileFacts(self.part))), 3, set())
        relative = stem.relative_to(self.root).as_posix() + '.step'
        self.assertTrue(relative.endswith('/Part v3.step'), relative)
        self.assertLessEqual(len(str(root)) + 1 + len(relative), 259)
        self.assertLess(len(relative), len('/'.join(folders)))

    def test_the_earlier_versions_of_a_design_whose_current_one_fails(self):
        self.part.open_error = 'Synthetic refusal'
        self.run_export(1)
        self.assertEqual(self.older(), [FOLDER + 'Part v3.f3d', FOLDER + 'Part v3.step'])

    def test_a_failure_keeps_the_record_of_a_file_saved_before(self):
        self.run_export(1, step=False)
        self.past[3].open_error = 'Synthetic refusal'
        self.run_export(1)
        self.assertEqual([f['path'] for f in self.versions('failed')['part', 3]['files']], [FOLDER + 'Part v3.f3d'])
        self.past[3].open_error = None
        self.run_export(1)
        self.assertEqual(self.older(), [FOLDER + 'Part v3.f3d', FOLDER + 'Part v3.step'])

    def test_a_broken_archive_is_not_left_behind(self):
        real = checks.inline

        def inline(paths, *args):
            if any('v3' in str(path) for path in paths):
                raise checks.BadExport('Synthetic damage')
            return real(paths, *args)
        with patch.object(checks, 'inline', inline):
            self.run_export(1)
        self.assertEqual(len(self.versions('failed')), 1)
        self.assertEqual(self.older(), [])

    def test_a_full_disk_stops_the_run(self):
        self.past[3].open_error = 'No space left on device'
        self.run_export()
        self.assertEqual(self.exporter.run_info['stopped_code'], 'disk_full')
        self.assertEqual(self.opened, [('part', 4), ('part', 3)])


class OlderVersionsPolicyTests(Base):
    def test_no_policy_touches_versions_from_the_account(self):
        self.run_export()
        before = {path: (self.root / path).read_bytes() for path in self.older()}
        for number, policy in enumerate(('delete', 'move', 'keep', 'delete'), 5):
            with self.subTest(policy=policy):
                self.part.versionNumber = number
                self.run_export(0, older_versions=policy)
                self.assertEqual(len(self.versions()), 3)
                for path, content in before.items():
                    self.assertEqual((self.root / path).read_bytes(), content)

    def test_delete_with_the_option_moves_instead(self):
        # Deleted first, v4 would be gone for good: the account cannot give it back here.
        self.run_export(older_versions='delete')
        self.part.versionNumber = 5
        fake.earlier(self.part)[4].open_error = 'Synthetic refusal'
        self.run_export(older_versions='delete')
        self.assertEqual(self.opened, [('part', 5)])
        self.assertEqual(self.manifest['runs'][-1]['older_versions'], 'move')
        self.assertEqual(sorted(self.versions()), [('part', n) for n in (1, 2, 3)])
        self.assertEqual(sum(path.endswith('.f3d') for path in self.older()), 4)

    def test_a_version_exported_while_current_is_not_exported_again(self):
        for policy in ('move', 'keep'):
            with self.subTest(policy=policy):
                part = fake.File('Part ' + policy, policy, version=3)
                self.files = [part]
                self.run_export(0)
                part.versionNumber = 4
                fake.earlier(part)
                self.run_export(1, older_versions=policy)
                self.assertEqual(self.opened, [(policy, 4)])
                self.assertEqual(self.counts['versions_up_to_date'], 1)
                self.assertEqual(part.versions_read, 0)

    def test_a_file_that_came_to_the_other_name_is_never_replaced_or_removed(self):
        self.run_export(1, step=False)
        theirs = self.root / FOLDER / 'Part v3.step'
        for error in ('Synthetic refusal', None):  # neither by the clean-up of a failure nor by the export
            with self.subTest(error=error):
                theirs.write_bytes(b'mine')
                self.past[3].open_error = error
                self.run_export(1)
                self.assertEqual(theirs.read_bytes(), b'mine')
        self.assertEqual([f['path'] for f in self.versions()['part', 3]['files']],
                         [FOLDER + 'Part v3.f3d', FOLDER + 'Part v3 (2).step'])
        self.run_export(1)
        self.assertEqual(self.opened, [])

    def test_the_step_of_another_design_is_never_replaced(self):
        self.part = fake.File('Part', 'a', version=2)
        past = fake.earlier(self.part)
        self.files = [self.part]
        self.run_export(1, step=False)
        self.part.name = past[1].name = 'Renamed'
        other = fake.File('Part', 'b', version=1)
        self.files = [self.part, other]
        self.run_export(0)
        other.versionNumber = 2
        self.run_export(0)  # b v1 moves to Older versions: its STEP takes the name a v1 has no STEP at
        taken = next(self.root / f['moved_to'] for e in self.manifest['entries'] if e['id'] == 'b' and e['version'] == 1
                     for f in e['moved_files'] if f['moved_to'].endswith('.step'))
        before = (taken.stat().st_ino, taken.read_bytes())
        self.run_export(1)
        self.assertEqual((taken.stat().st_ino, taken.read_bytes()), before)
        recorded = [f.get('moved_to') or f['path'] for e in self.manifest['entries']
                    for f in e.get('moved_files') or e.get('files') or []]
        self.assertEqual(len(recorded), len(set(recorded)))

    def test_a_file_already_at_the_name_is_never_replaced(self):
        theirs = self.root / FOLDER / 'Part v3.f3d'
        theirs.parent.mkdir(parents=True)
        theirs.write_bytes(b'mine')
        self.run_export(1)
        self.assertEqual(theirs.read_bytes(), b'mine')
        self.assertIn(FOLDER + 'Part v3 (2).f3d', self.older())
        self.run_export(1)
        self.assertEqual(self.opened, [])


class RecordTests(Base):
    def test_check_status_report_and_schema(self):
        self.past[1].open_error = 'Synthetic refusal'
        self.run_export()
        validate(self.manifest, *[json.loads((ROOT / 'docs/manifest-schema.json').read_text())] * 2)
        totals = checks.check_folder(self.root)
        self.assertEqual((totals['designs'], totals['versions'], totals['failed']), (1, 2, 1))
        text, facts = self.status()
        self.assertIn('Earlier versions in this folder: 2 saved and 1 failed', text)
        self.assertIn('Earlier versions this run: 2 exported, 0 up to date', text)
        self.assertIn('Designs in this folder: 1 saved', text)
        self.assertEqual(facts['groups']['versions']['done'], 2)
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        self.assertIn('Earlier versions from your account', page)
        self.assertIn('Part v3', page)
        self.assertIn('1 design exported', page)
        rows = list(csv.DictReader(io.StringIO(report.render_csv(self.manifest, {}))))
        row = next(row for row in rows if row['version'] == '3')
        self.assertEqual((row['kind'], row['archive']), ('version', FOLDER + 'Part v3.f3d'))
        data = report.summary(self.counts, self.exporter.run_info, self.manifest, self.root)
        self.assertIn(['Earlier versions exported', 2], data['rows'])
        self.assertEqual(data['failures'][0]['name'], 'Part v1')
        (self.root / FOLDER / 'Part v2.step').unlink()
        self.assertEqual(checks.check_folder(self.root)['missing'], 1)

    def test_a_lost_manifest_save_is_recovered_from_the_journal(self):
        saves = []
        real = Exporter.save

        def save(exporter):
            if len(saves) >= 2:  # the start, and before the earlier versions: then the computer went off
                raise KeyboardInterrupt
            saves.append(1)
            real(exporter)
        with patch.object(Exporter, 'save', save), self.assertRaises(KeyboardInterrupt):
            self.run_export()
        self.run_export()
        self.assertEqual(self.opened, [])
        self.assertEqual((len(self.versions()), len(self.manifest['entries'])), (3, 4))

    def test_versions_are_no_part_of_the_link_map(self):
        assembly = fake.File('Assembly', 'assembly', version=2, references=0)
        assembly.childReferences = fake.Collection(self.part)
        assembly.hasChildReferences = True
        fake.earlier(assembly)
        self.files = [assembly, self.part]
        self.run_export()
        found = checks.inserted_designs(self.manifest)
        self.assertEqual([(item['entry']['kind'], item['inserted'][0]['path']) for item in found],
                         [('design', 'Hub/Project/Part v4.f3d')])

    def test_progress_text(self):
        seen = []
        self.run_export(1, progress=lambda state: seen.append((command.describe(state), command.bar(state)))
                        if state['kind'] == 'version' else None)
        self.assertTrue(any('Earlier versions, design 1 of 1: Part v3' in text for text, _ in seen))
        self.assertEqual({bar for _, bar in seen}, {(1, 0)})


class JobTests(Base):
    def settings(self, **values):
        return autorun.check_settings(dict(output=str(self.root), **values))

    def test_the_autorun_field(self):
        self.assertEqual(self.settings()[1].cloud_versions, 0)
        for value in (0, 3, 'all'):
            self.assertEqual(self.settings(cloud_versions=value)[1].cloud_versions, value)
        for value in (-1, True, 1.5, '3', None, []):
            with self.assertRaisesRegex(ValueError, 'cloud_versions must be'):
                self.settings(cloud_versions=value)

    def test_the_protocol_field(self):
        job = dict(protocol=1, id='j', requested='2026-12-21T00:00:00Z', output_dir=str(self.root), cloud_versions=2)
        self.assertEqual(jobs.validate(job, 'j').config['cloud_versions'], 2)
        self.assertIn('cloud_versions', jobs.FEATURES)
        with self.assertRaises(jobs.JobError):
            jobs.validate(dict(job, cloud_versions='some'), 'j')

    def test_the_command_line(self):
        parser = launcher.build_parser()
        self.assertIsNone(parser.parse_args(['export', 'o']).cloud_versions)
        self.assertEqual(parser.parse_args(['export', 'o', '--cloud-versions', '3']).cloud_versions, 3)
        self.assertEqual(parser.parse_args(['export', 'o', '--cloud-versions', 'all']).cloud_versions, 'all')
        for value in ('0', '-1', 'some'):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                parser.parse_args(['export', 'o', '--cloud-versions', value])
        installed = self.root / 'addin'
        installed.mkdir()
        for value in (None, 3, 'all'):
            with patch.object(launcher, 'update_addin'):
                launcher.install(installed, self.root / 'out', 'export', cloud_versions=value)
            self.assertEqual(json.loads((installed / 'autorun.json').read_text()).get('cloud_versions'), value)


if __name__ == '__main__':
    unittest.main()
