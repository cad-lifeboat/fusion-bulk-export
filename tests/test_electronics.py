"""The Electronics option: boards, schematics and libraries through the preview adsk.electron API."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import checks, core, fusion, jobs, journal, report


def board(name='Board', identity='board-1', extension='fbrd'):
    return fake.File(name, identity, extension=extension)


class Base(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = NS(documents=fake.Documents())
        self.adapter = fusion.FusionAdapter(self.app)
        self.addCleanup(patch.stopall)
        patch.object(fusion.adsk, 'doEvents', fake.do_events).start()
        patch.object(fusion, 'ELECTRONICS_SETTLE_SECONDS', 0).start()
        patch.object(fusion.time, 'sleep', lambda _: None).start()

    def exporter(self, on=True):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.electronics = on
        return exporter

    def run_files(self, files, on=True):
        exporter = self.exporter(on)
        counts = exporter.run(fake.data(files))
        return exporter, counts

    def names(self, exporter):
        return sorted(f['path'].rsplit('/', 1)[-1] for e in exporter.manifest['entries'] for f in e['files'])


class OffByDefaultTests(Base):
    def test_the_option_is_off_by_default(self):
        self.assertFalse(core.Exporter(self.root, self.adapter).electronics)
        self.assertFalse(core.Exporter(self.root, self.adapter).retry_electronics)

    def test_off_they_are_unsupported_with_the_option_in_the_reason_and_never_opened(self):
        files = [board('B', 'b'), board('S', 's', 'fsch'), board('L', 'l', 'flbr'), board('P', 'p', 'fprj')]
        exporter, counts = self.run_files(files, on=False)
        self.assertEqual((counts['unsupported'], counts.get('electronics', 0)), (4, 0))
        for entry in exporter.manifest['entries']:
            self.assertEqual(entry['status'], 'unsupported')
            self.assertIn('turn on the Electronics option', entry['error'])
        self.assertEqual([f.calls for f in files], [0, 0, 0, 0])
        self.assertEqual(exporter.manifest['entries'][0]['kind'], 'file')
        row = report.items(exporter.manifest)[0]
        self.assertIn('--electronics', row['next_step'])


class ExportTests(Base):
    def test_a_board_is_written_as_brd_pdf_and_step(self):
        exporter, counts = self.run_files([board()])
        entry = exporter.manifest['entries'][0]
        self.assertEqual((entry['kind'], entry['status']), ('electronics', 'done'))
        self.assertEqual(counts['electronics'], 1)
        self.assertEqual(self.names(exporter), ['Board v3 board.pdf', 'Board v3.brd', 'Board v3.step'])
        self.assertEqual([f['role'] for f in entry['files']], ['brd', 'pdf', 'step'])
        self.assertTrue((self.root / 'Hub' / 'Project' / 'Board v3.brd').read_bytes().startswith(b'<?xml'))
        self.assertEqual(self.app.documents.count, 0)  # closed
        self.assertEqual(entry['files'][0]['sha256'], checks.file_sha256(self.root / entry['files'][0]['path']))

    def test_a_schematic_is_written_as_sch_and_pdf(self):
        exporter, counts = self.run_files([board('Sch', 's', 'fsch')])
        self.assertEqual(self.names(exporter), ['Sch v3 schematic.pdf', 'Sch v3.sch'])
        self.assertEqual(counts['electronics'], 1)

    def test_a_library_is_written_as_lbr(self):
        exporter, _ = self.run_files([board('Lib', 'l', 'flbr')])
        self.assertEqual(self.names(exporter), ['Lib v3.lbr'])

    def test_a_project_writes_nothing_and_is_covered(self):
        project = board('Proj', 'p', 'fprj')
        exporter, counts = self.run_files([project])
        entry = exporter.manifest['entries'][0]
        self.assertEqual((entry['status'], entry['files'], counts['electronics']), ('done', [], 1))
        self.assertIn('own files', entry['covered'])
        self.assertEqual(project.calls, 0)  # never opened
        self.assertEqual(counts['unsupported'], 0)
        _, counts = self.run_files([project])
        self.assertEqual(counts['electronics_up_to_date'], 1)
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)

    def test_a_board_and_a_schematic_with_one_name_keep_that_name(self):
        exporter, _ = self.run_files([board('X', 'b'), board('X', 's', 'fsch')], )
        self.assertEqual(self.names(exporter), ['X v3 board.pdf', 'X v3 schematic.pdf', 'X v3.brd', 'X v3.sch', 'X v3.step'])
        self.assertFalse(any('~' in f['path'] for e in exporter.manifest['entries'] for f in e['files']))
        self.assertEqual([f['role'] for f in exporter.manifest['entries'][0]['files']], ['brd', 'pdf', 'step'])

    def test_electronics_come_after_the_designs_and_drawings(self):
        exporter, _ = self.run_files([board(), fake.File('Sheet', 'd', extension='f2d'), fake.File('Part', 'p')])
        self.assertEqual([e['kind'] for e in exporter.manifest['entries']], ['design', 'drawing', 'electronics'])

    def test_one_file_is_open_at_a_time_and_fusion_settles_after_each(self):
        settled = []
        original = self.adapter.settle_electronics

        def spy():
            settled.append(self.app.documents.count)
            original()
        self.adapter.settle_electronics = spy
        self.run_files([board('A', 'a'), board('B', 'b', 'fsch'), board('C', 'c', 'flbr')])
        self.assertEqual(settled, [0, 0, 0])  # after the close, before the next open (the fake asserts one at a time)

    def test_a_rerun_is_up_to_date_and_opens_nothing(self):
        file = board()
        self.run_files([file])
        calls = file.calls
        _, counts = self.run_files([file])
        self.assertEqual((counts['electronics_up_to_date'], counts.get('electronics', 0)), (1, 0))
        self.assertEqual(file.calls, calls)

    def test_a_new_version_is_exported_again_beside_the_old(self):
        file = board()
        self.run_files([file])
        file.versionNumber = 4
        _, counts = self.run_files([file])
        self.assertEqual(counts['electronics'], 1)
        self.assertEqual(sorted(p.name for p in (self.root / 'Hub' / 'Project').glob('*.brd')), ['Board v3.brd', 'Board v4.brd'])

    def test_a_missing_file_is_exported_again(self):
        file = board()
        exporter, _ = self.run_files([file])
        (self.root / exporter.manifest['entries'][0]['files'][0]['path']).unlink()
        _, counts = self.run_files([file])
        self.assertEqual(counts['electronics'], 1)

    def test_the_file_is_opened_shown_and_closed_without_saving(self):
        file = board()
        self.run_files([file])
        self.assertIs(file.opened_visible, True)
        self.assertEqual([d.closes for d in file.documents], [[False]])


class MissingApiTests(Base):
    def test_without_adsk_electron_they_are_unsupported_with_the_version_reason(self):
        files = [board('B', 'b'), board('S', 's', 'fsch')]
        with patch.dict(sys.modules, {'adsk.electron': None}):
            exporter, counts = self.run_files(files + [fake.File('Part', 'p')])
        self.assertEqual((counts['unsupported'], counts['exported']), (2, 1))
        for entry in exporter.manifest['entries'][1:]:
            self.assertEqual(entry['status'], 'unsupported')
            self.assertEqual(entry['error'], 'Electronics files need Fusion from May 2026 or later.')
        self.assertEqual(self.app.documents.count, 0)
        row = report.items(exporter.manifest)[1]
        self.assertIn('May 2026', row['next_step'])
        _, counts = self.run_files(files)  # on a newer Fusion the same files are exported
        self.assertEqual(counts['electronics'], 2)

    def test_a_missing_class_fails_the_file_with_a_reason(self):
        electron = sys.modules['adsk.electron']
        saved = electron.Board
        del electron.Board
        try:
            exporter, counts = self.run_files([board(), board('L', 'l', 'flbr')])
        finally:
            electron.Board = saved
        self.assertEqual((counts['failed'], counts['electronics']), (1, 1))
        self.assertIn('no Board', exporter.manifest['entries'][0]['error'])
        self.assertEqual(self.app.documents.count, 0)


class FailureTests(Base):
    def test_an_export_that_raises_fails_the_file_and_the_run_goes_on(self):
        bad = board('Bad', 'bad')
        bad.electron_fail = {'brd': 'Synthetic export failure'}
        exporter, counts = self.run_files([bad, board('Good', 'good')])
        first, second = exporter.manifest['entries']
        self.assertEqual((first['status'], second['status']), ('failed', 'done'))
        self.assertIn('Synthetic export failure', first['error'])
        self.assertEqual((counts['failed'], counts['electronics']), (1, 1))
        self.assertEqual(self.app.documents.count, 0)
        bad.electron_fail = {}
        _, counts = self.run_files([bad, board('Good', 'good')])  # a failure is tried again
        self.assertEqual((counts['electronics'], counts['electronics_up_to_date']), (1, 1))

    def test_an_export_answering_false_fails_the_file(self):
        bad = board('Bad', 'bad')
        bad.electron_false = ('brd',)
        exporter, _ = self.run_files([bad])
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'failed')

    def test_an_extra_format_that_fails_is_recorded_and_the_file_still_counts(self):
        file = board()
        file.electron_fail = {'step': '3d'}
        exporter, counts = self.run_files([file])
        entry = exporter.manifest['entries'][0]
        self.assertEqual((entry['status'], counts['electronics']), ('done', 1))
        self.assertEqual(self.names(exporter), ['Board v3 board.pdf', 'Board v3.brd'])
        self.assertIn('STEP', entry['format_errors'] and report.formats_note(entry))
        self.assertEqual(self.app.documents.count, 0)
        calls = file.calls
        _, counts = self.run_files([file])  # not opened again just for the format it could not write
        self.assertEqual((counts['electronics_up_to_date'], file.calls), (1, calls))

    def test_a_file_that_is_not_whole_fails_the_file(self):
        file = board('Cut', 'cut', 'fsch')
        file.electron_content = {'sch': b'<?xml version="1.0"?><eagle><drawing>'}
        with patch.object(fusion, 'ELECTRONICS_WRITE_WAIT', 1):
            exporter, _ = self.run_files([file])
        entry = exporter.manifest['entries'][0]
        self.assertEqual(entry['status'], 'failed')
        self.assertIn('XML', entry['error'])
        self.assertEqual(entry['files'], [])

    def test_a_wait_for_a_file_that_never_comes_is_bounded(self):
        file = board('Never', 'never', 'flbr')
        with patch.object(fusion, 'ELECTRONICS_WRITE_WAIT', 1), patch.object(fusion, 'write_electronics', lambda *a: None):
            exporter, _ = self.run_files([file])
        entry = exporter.manifest['entries'][0]
        self.assertEqual((entry['status'], entry['error'].endswith('Fusion wrote no file')), ('failed', True))

    def test_a_file_that_times_out_is_closed_and_three_in_a_row_stop_the_rest(self):
        files = []
        for n in range(5):
            file = board('Board %d' % n, 'b%d' % n)
            file.electron_delay = 10 ** 6
            files.append(file)
        with patch.object(fusion, 'ELECTRONICS_OPEN_TIMEOUT', 0):
            exporter, counts = self.run_files(files)
        entries = exporter.manifest['entries']
        self.assertEqual([e['status'] for e in entries], ['failed'] * 3 + ['skipped'] * 2)
        self.assertEqual({e['error'] for e in entries[3:]}, {core.ELECTRONICS_STUCK})
        self.assertTrue(exporter.run_info['electronics_stuck'])
        self.assertEqual(sum(f.calls for f in files[3:]), 0)
        self.assertEqual(self.app.documents.count, 0)
        self.assertIn(report.ELECTRONICS_STUCK_NOTE, report.summary(counts, exporter.run_info, exporter.manifest, '')['notes'])

    def test_a_file_the_person_has_open_with_edits_is_left_alone(self):
        file = board()
        document = self.app.documents.open(file, True)
        document.isModified = True
        exporter, _ = self.run_files([file])
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'skipped')
        self.assertEqual(document.closes, [])

    def test_cancel_closes_the_file(self):
        file = board()
        exporter = self.exporter()
        exporter.run(fake.data([file]), cancelled=lambda: True)
        self.assertEqual(self.app.documents.count, 0)


class CrashTests(Base):
    def test_a_crash_leaves_a_marker_that_skips_the_file_until_retry(self):
        file = board()
        exporter = self.exporter()

        def crash(self, options):
            raise fake.FusionCrashed('Fusion crashed')
        with patch.object(fake.ElectronExportManager, 'execute', crash):
            with self.assertRaises(fake.FusionCrashed):
                exporter.run(fake.data([file]))
        saved = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual([e['status'] for e in saved['entries']], ['crashed'])
        # The next process: the lock is stale, the journal is replayed and the file is skipped, not opened.
        (self.root / 'export.lock').write_text(json.dumps(dict(pid=os.getpid() + 1, host=socket.gethostname(),
                                                               started=time.time() - 60)))
        calls = file.calls
        with patch('fusion_bulk_export.lock.process_alive', return_value=False):
            again = self.exporter()
            again.run(fake.data([file]))
        self.assertEqual((file.calls, again.manifest['entries'][0]['status']), (calls, 'crashed'))
        row = report.items(again.manifest)[0]
        self.assertIn('--retry-electronics', row['next_step'])
        again.retry_electronics = True
        again.run(fake.data([file]))
        self.assertEqual(again.manifest['entries'][0]['status'], 'done')

    def test_retrying_drawings_does_not_retry_electronics(self):
        file = board()
        exporter, _ = self.run_files([file])
        entry = exporter.manifest['entries'][0]
        entry.update(status='crashed')
        exporter.record(entry)
        exporter.save()
        exporter.retry_drawings = True
        calls = file.calls
        exporter.run(fake.data([file]))
        self.assertEqual(file.calls, calls)

    def test_the_script_reads_the_start_of_an_electronics_file_like_a_drawings(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('autorun_script', Path(__file__).resolve().parent.parent / 'scripts' / 'autorun.py')
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        entry = dict(key='k', kind='electronics', status='crashed')
        journal.Journal(self.root / 'manifest.journal').append(entry)
        self.assertIsInstance(script.drawing_since(self.root), float)


class StuckWordingTests(unittest.TestCase):
    def script(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('autorun_script', Path(__file__).resolve().parent.parent / 'scripts' / 'autorun.py')
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        return script

    def test_the_stuck_lines_name_what_fusion_was_opening(self):
        script = self.script()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            for entry, kind, word in ((dict(key='k', kind='drawing', status='crashed'), 'drawing', 'one drawing'),
                                      (dict(key='k', kind='electronics', status='crashed'), 'electronics',
                                       'one electronics file')):
                (output / 'manifest.journal').unlink(missing_ok=True)
                journal.Journal(output / 'manifest.journal').append(entry)
                self.assertEqual(script.started_kind(output), kind)
                script.STUCK_KIND[0] = kind
                self.assertIn(word, script.stuck_line())
                self.assertIn('that ' + word.split('one ')[1] + ' is skipped', script.stuck_quit_line())
                self.assertIn('without that ' + word.split('one ')[1], script.restart_decision(script.EXIT_STUCK, {}, 0, 3, 0)[1])
        script.STUCK_KIND[0] = 'drawing'


class CheckTests(Base):
    def facts(self, role, data):
        path = self.root / ('x.' + role)
        path.write_bytes(data)
        return checks.electronics_facts(path, role)

    def test_whole_eagle_files_pass(self):
        for role in ('brd', 'sch', 'lbr'):
            self.assertEqual(self.facts(role, fake.EAGLE), [])

    def test_broken_xml_fails(self):
        self.assertTrue(self.facts('brd', fake.EAGLE[:-20]))
        self.assertTrue(self.facts('sch', b''))
        self.assertTrue(self.facts('lbr', b'not xml at all'))

    def test_xml_that_is_not_eagle_fails(self):
        problems = self.facts('brd', b'<?xml version="1.0"?><svg/>')
        self.assertEqual(problems, ['BRD is not an EAGLE file (its first element is not "eagle")'])

    def test_step_and_pdf_use_the_existing_checks(self):
        self.assertEqual(self.facts('step', fake.step_text(1)), [])
        self.assertTrue(self.facts('step', fake.step_text(1, complete=False)))
        self.assertEqual(self.facts('pdf', b'%PDF-1.7\n%%EOF'), [])
        self.assertTrue(self.facts('pdf', b'%PDF-1.7\n'))

    def test_the_check_command_counts_and_flags_electronics(self):
        self.run_files([board(), board('S', 's', 'fsch'), board('P', 'p', 'fprj')])
        result = checks.check_folder(self.root)
        self.assertEqual((result['electronics'], result['electronics_bad'], result['failed_checks']), (3, 0, 0))
        path = self.root / 'Hub' / 'Project' / 'S v3.sch'
        path.write_bytes(fake.EAGLE[:-15])  # cut off after export
        result = checks.check_folder(self.root)
        self.assertEqual((result['electronics_bad'], result['failed_checks']), (1, 1))


class ReportTests(Base):
    def test_the_report_csv_and_summary_list_electronics(self):
        exporter, counts = self.run_files([board(), board('P', 'p', 'fprj'), board('Bad', 'bad', 'flbr')])
        page, table = report.write(exporter)
        html = Path(page).read_text(encoding='utf-8')
        self.assertIn('<h2>Electronics</h2>', html)
        for label in ('BRD', 'PDF', 'STEP'):
            self.assertIn('>%s</a>' % label, html)
        self.assertIn('electronics', Path(table).read_text(encoding='utf-8-sig'))
        data = report.summary(counts, exporter.run_info, exporter.manifest, self.root)
        self.assertIn(['Electronics files exported', 3], data['rows'])
        self.assertIn('Exported 3 electronics files (EAGLE files, PDF, and STEP).', data['notes'])

    def test_a_note_says_a_project_is_covered(self):
        exporter, _ = self.run_files([board('P', 'p', 'fprj')])
        self.assertIn('own files', report.items(exporter.manifest)[0]['note'])


class SettingsTests(unittest.TestCase):
    def test_the_job_and_config_keys_are_booleans_off_by_default(self):
        from fusion_bulk_export import autorun
        self.assertIn('electronics', jobs.FEATURES)
        selection = autorun.check_settings(dict(output='x'))
        self.assertEqual(selection[1].electronics_options, (False, False))
        selection = autorun.check_settings(dict(output='x', electronics=True, retry_electronics=True))
        self.assertEqual(selection[1].electronics_options, (True, True))
        with self.assertRaises(ValueError):
            autorun.check_settings(dict(output='x', electronics='yes'))

    def test_the_command_line_has_the_flags_and_writes_them_into_the_job(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('autorun_script', Path(__file__).resolve().parent.parent / 'scripts' / 'autorun.py')
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        text = Path(script.__file__).read_text(encoding='utf-8')
        self.assertIn("'--electronics'", text)
        self.assertIn("'--retry-electronics'", text)
        line = script.count_line({'exported': 1, 'electronics': 2})
        self.assertTrue(line.endswith('; Exported 2 electronics files.'))


if __name__ == '__main__':
    unittest.main()
