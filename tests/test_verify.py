"""Output checker on synthetic export folders."""
import gzip
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
import zipfile

spec = importlib.util.spec_from_file_location(
    'verify_export', Path(__file__).parent.parent / 'scripts' / 'verify-export.py')
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

STEP = ('ISO-10303-21;\nHEADER;\nFILE_SCHEMA((\'AUTOMOTIVE_DESIGN\'));\nENDSEC;\nDATA;\n'
        + '#1=MANIFOLD_SOLID_BREP(\'\',#2);\n#3=MANIFOLD_SOLID_BREP(\'\',#4);\n'
        + '/* padding */\n' * 200 + 'ENDSEC;\nEND-ISO-10303-21;\n')


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def build(self, step=STEP, solids=2, archive='.f3z', distinct=None):
        with zipfile.ZipFile(self.root / ('a' + archive), 'w') as out:
            out.writestr('Manifest.json', '{}')
            out.writestr('part.f3d', 'x')
            out.writestr('Manifest.dat', 'x')
            out.writestr('FusionAssetName[Active]/x', 'x')
        (self.root / 'a.step').write_bytes(step.encode('utf-8'))  # same bytes on every platform
        entry = dict(id='f1', name='Secret Name', status='done', visible_solid_bodies=solids,
                     files=[dict(path='a' + archive), dict(path='a.step')])
        if distinct is not None:
            entry['visible_solid_bodies_distinct'] = distinct
        (self.root / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))

    def run_check(self, *flags):
        stream = io.StringIO()
        with redirect_stdout(stream):
            status = verify.main([str(self.root), *flags])
        return status, stream.getvalue()

    def test_valid_export_passes_without_printing_names(self):
        self.build()
        status, text = self.run_check()
        self.assertEqual(status, 0, text)
        self.assertNotIn('Secret Name', text)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['solids_match'], 1)

    def test_step_bom_and_long_trailing_whitespace(self):
        self.build(step='\ufeff' + STEP.replace('\n', '\r\n') + ' \r\n' * 1000)
        self.assertEqual(self.run_check()[0], 0)

    def test_autorun_step_edges(self):
        cases = [
            ('bom', b'\xef\xbb\xbf' + STEP.encode(), 0),
            ('crlf', STEP.replace('\n', '\r\n').encode(), 0),
            ('split header', STEP.replace('ISO-10303-21;', 'ISO-10303-21\r\n;', 1).encode(), 0),
            ('trailing whitespace', STEP.encode() + b' \r\n\t' * (1 << 19), 0),
            ('mid entity', STEP[:STEP.index('#3=') + 12].encode(), 1),
            ('gzip', gzip.compress(STEP.encode()), 1),
            ('empty', b'', 1),
        ]
        for label, data, expected in cases:
            with self.subTest(case=label):
                self.build()
                (self.root / 'a.step').write_bytes(data)
                stream = io.StringIO()
                with redirect_stdout(stream):
                    status = verify.autorun.main(['check', str(self.root)])
                self.assertEqual(status, expected, stream.getvalue())
                if expected:
                    self.assertIn('STEP', stream.getvalue())

    def test_problem_paths_are_private_unless_names(self):
        self.build()
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        manifest['entries'][0]['files'][0]['path'] = 'Private Design.f3d'
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        status, text = self.run_check()
        self.assertEqual(status, 1)
        self.assertNotIn('Private Design', text)
        self.assertIn('Private Design', self.run_check('--names')[1])

    def test_empty_manifest_matches_autorun_success(self):
        (self.root / 'manifest.json').write_text('{"entries":[]}')
        self.assertEqual(self.run_check()[0], 0)

    def test_step_garbage_and_mid_file_truncation_fail(self):
        for data in (STEP + 'garbage', STEP[:100]):
            with self.subTest(data_length=len(data)):
                self.build(step=data)
                self.assertEqual(self.run_check()[0], 1)

    def test_invalid_and_truncated_archives_fail(self):
        self.build(archive='.f3d')
        with zipfile.ZipFile(self.root / 'a.f3d', 'w') as archive:
            archive.writestr('unrelated.txt', 'x')
        self.assertEqual(self.run_check()[0], 1)
        (self.root / 'a.f3d').write_bytes(b'PK')
        self.assertEqual(self.run_check()[0], 1)

    def test_zip64_members_are_streamed(self):
        self.build(archive='.f3d')
        with zipfile.ZipFile(self.root / 'a.f3d', 'w') as archive:
            for name in ('Manifest.dat', 'FusionAssetName[Active]/x'):
                with archive.open(name, 'w', force_zip64=True) as member:
                    member.write(b'x')
        self.assertEqual(self.run_check()[0], 0)

    def test_moved_versions_extras_and_hashed_layout(self):
        self.build()
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        folder = self.root / 'Hub~123'
        folder.mkdir()
        for info in manifest['entries'][0]['files']:
            source = self.root / info['path']
            source.rename(folder / source.name)
            info['path'] = 'Hub~123/' + source.name
        manifest['entries'].append(dict(status='moved', files=[dict(path='old.f3d')]))
        (self.root / 'extra.step').write_text('not an exported STEP')
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(self.run_check()[0], 0)

    def test_autorun_problem_paths_are_private(self):
        spec = importlib.util.spec_from_file_location(
            'autorun_verify_test', Path(__file__).parent.parent / 'scripts' / 'autorun.py')
        autorun = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(autorun)
        self.build()
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        manifest['entries'][0]['files'][0]['path'] = 'Private Design.f3d'
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        stream = io.StringIO()
        with redirect_stdout(stream):
            status = autorun.check(self.root)
        self.assertEqual(status, 1)
        self.assertNotIn('Private Design', stream.getvalue())

    def test_names_flag_shows_names(self):
        self.build()
        (self.root / 'a.step').unlink()
        status, text = self.run_check('--names')
        self.assertEqual(status, 1)
        self.assertIn('Secret Name', text)
        self.assertNotIn('Secret Name', self.run_check()[1])

    def test_manifest_solid_count_and_skipped_drawings(self):
        self.build(solids=2)
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        del manifest['entries'][0]['visible_solid_bodies']
        manifest['entries'][0]['solid_bodies'] = 2
        manifest['entries'].append(dict(id='d', name='Drawing', status='skipped',
                                        error='Not a Fusion design: f2d', files=[]))
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        status, text = self.run_check()
        self.assertEqual(status, 0, text)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['not_designs'], 1)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['solids_match'], 1)

    def drawing_folder(self, files):
        entry = dict(id='d', name='Secret Drawing', kind='drawing', status='done', files=[])
        for name, role, data in files:
            (self.root / name).write_bytes(data)
            entry['files'].append(dict(path=name, role=role, bytes=len(data)))
        (self.root / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))

    GOOD_DRAWINGS = [
        ('d.dxf', 'dxf', b'  0\r\nSECTION\r\n  2\r\nHEADER\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n'),
        ('d.dwg', 'dwg', b'AC1032' + bytes(100)),
        ('d.pdf', 'pdf', b'%PDF-1.7\n' + b'x' * 3000 + b'\ntrailer\n%%EOF\n'),
    ]

    def test_good_drawing_files_pass(self):
        self.drawing_folder(self.GOOD_DRAWINGS)
        status, text = self.run_check()
        self.assertEqual(status, 0, text)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['drawings_bad'], 0)

    def test_empty_and_truncated_drawing_files_fail(self):
        bad = {
            'dxf': [b'', b'  0\nSECTION\n  2\nHEADER\n', b'hello\nEOF\n'],
            'dwg': [b'', b'AC', b'PK\x03\x04' + bytes(50)],
            'pdf': [b'', b'%PDF-1.7\n' + b'x' * 3000, b'%PDF-1.7\n%%EOF\n' + b'x' * 3000, b'nope\n%%EOF\n'],
        }
        for role, samples in bad.items():
            for data in samples:
                with self.subTest(role=role, data=data[:12]):
                    self.drawing_folder([('d.' + role, role, data)])
                    status, text = self.run_check()
                    self.assertEqual(status, 1, text)
                    self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['drawings_bad'], 1)
                    self.assertIn('PROBLEM', text)
                    self.assertNotIn('Secret Drawing', text)
                    self.assertNotIn('d.' + role, text)

    def test_unsupported_files_are_not_failures(self):
        self.build()
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        manifest['entries'].append(dict(id='b', name='Board', kind='file', status='unsupported', files=[],
                                        error='Fusion cannot export this file type through its API (.fbrd)'))
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        status, text = self.run_check()
        self.assertEqual(status, 0, text)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['unsupported'], 1)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['failed_checks'], 0)

    def test_plain_archive_passes(self):
        self.build(archive='.f3d')
        self.assertEqual(self.run_check()[0], 0)

    def test_unsupported_member_compression_is_counted_not_fatal(self):
        self.build(archive='.f3d')
        with zipfile.ZipFile(self.root / 'a.f3d') as archive:
            first = archive.infolist()[0].filename
        real_open = zipfile.ZipFile.open

        def fussy(archive, member, *args, **kwargs):
            name = member.filename if isinstance(member, zipfile.ZipInfo) else member
            if name == first:
                raise NotImplementedError('That compression method is not supported')
            return real_open(archive, member, *args, **kwargs)
        with unittest.mock.patch.object(zipfile.ZipFile, 'open', fussy):
            status, text = self.run_check()
            self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['members_not_crc_checked'], 1)
        self.assertEqual(status, 0, text)

    def test_truncated_step_and_solid_mismatch_fail(self):
        self.build(step=STEP.replace('END-ISO-10303-21;', ''), solids=4, distinct=3)
        status, text = self.run_check()
        self.assertEqual(status, 1)
        self.assertIn('truncated', text)
        self.assertIn('NOTE STEP has 2 solids, fewer than the 3 distinct ones Fusion showed', text)

    def test_solid_mismatch_is_a_note_unless_strict(self):
        self.build(solids=3, distinct=3)
        status, text = self.run_check()
        self.assertEqual(status, 0, text)
        self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['solids_differ'], 1)
        status, text = self.run_check('--strict')
        self.assertEqual(status, 1)
        self.assertIn('PROBLEM STEP has 2 solids', text)

    def test_a_count_between_fusions_counts_is_only_noted(self):
        # Seen on real Fusion: STEP files with about twice Fusion's count, or between its counts.
        for solids, distinct in ((1, None), (1, 1), (4, 1)):  # the STEP holds 2
            self.build(solids=solids, distinct=distinct)
            status, text = self.run_check('--strict')
            self.assertEqual(status, 0, text)
            self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['solids_differ'], 0)
            self.assertEqual(verify.autorun.package_checks().check_folder(self.root)['solids_noted'], 1)
            self.assertNotIn('NOTE', text)


class CheckFolderTests(unittest.TestCase):
    """Check this folder on a real (synthetic) export: hashes, journal, no Fusion needed."""
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        from tests import fake_adsk as fake
        fake.install()
        from types import SimpleNamespace as NS
        from fusion_bulk_export.core import Exporter
        from fusion_bulk_export.fusion import FusionAdapter
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = fake
        self.exporter = Exporter(self.root, FusionAdapter(NS(documents=fake.Documents())))
        empty = fake.File('Empty', 'empty')
        empty.step_solids = empty.step_hidden_solids = 0  # nothing at all, hidden bodies included
        self.exporter.run(fake.data([fake.File('A', 'a'), empty]))
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))

    def test_clean_export_checks_out_and_reports_the_empty_step(self):
        from fusion_bulk_export import checks
        shown = []
        totals = checks.check_folder(self.root, show=lambda *args: shown.append(args))
        self.assertEqual(totals['failed_checks'], 0)
        self.assertEqual((totals['done'], totals['designs'], totals['warnings']), (2, 2, 1))
        self.assertEqual(totals['solids_differ'], 1)
        notes = [n for args in shown for n in args[4]]
        self.assertIn('STEP has no bodies (2 solid bodies in the design)', notes)
        self.assertEqual(checks.check_folder(self.root, strict=True)['failed_checks'], 1)

    def test_changed_and_missing_files_are_problems(self):
        from fusion_bulk_export import checks
        first, second = self.manifest['entries']
        path = self.root / first['files'][1]['path']
        data = path.read_bytes()
        path.write_bytes(data.replace(b'synthetic padding', b'synthetic paddinG'))  # same size, other bytes
        (self.root / second['files'][0]['path']).unlink()
        totals = checks.check_folder(self.root)
        self.assertEqual((totals['changed'], totals['missing'], totals['failed_checks']), (1, 1, 2))

    def test_items_still_in_the_journal_are_checked(self):
        from fusion_bulk_export import checks
        entry = dict(self.manifest['entries'][0], key='["x"]', files=[dict(path='gone.step', bytes=1, sha256='0')])
        (self.root / 'manifest.journal').write_text(json.dumps(dict(entry=entry)) + '\n')
        self.assertEqual(checks.check_folder(self.root)['missing'], 1)

    def test_verify_script_wraps_the_check(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            status = verify.main([str(self.root)])
        self.assertEqual(status, 0, stream.getvalue())
        self.assertIn('NOTE STEP has no bodies', stream.getvalue())
        self.assertNotIn('Empty', stream.getvalue())


class ReadOnlyVerificationTests(unittest.TestCase):
    setUp = CheckFolderTests.setUp

    def test_check_replays_latest_failure_without_consuming_journal(self):
        from fusion_bulk_export import checks
        from fusion_bulk_export.journal import Journal
        entry = dict(self.manifest['entries'][0], status='failed', error='interrupted')
        path = self.root / 'manifest.journal'
        Journal(path).append(entry)
        before = path.read_bytes()
        manifest = (self.root / 'manifest.json').read_bytes()
        totals = checks.check_folder(self.root)
        self.assertEqual(totals['failed'], 1)
        self.assertEqual(totals['failed_checks'], 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual((self.root / 'manifest.json').read_bytes(), manifest)

    def test_same_size_changed_upload_is_not_reported_as_good(self):
        import hashlib
        from fusion_bulk_export import checks
        path = self.root / 'upload.bin'
        path.write_bytes(b'new!')
        entry = dict(key='upload', kind='file', status='done', files=[dict(
            path=path.name, bytes=4, sha256=hashlib.sha256(b'old!').hexdigest())])
        (self.root / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))
        totals = checks.check_folder(self.root)
        self.assertEqual((totals['changed'], totals['failed_checks']), (1, 1))
        self.assertEqual(path.read_bytes(), b'new!')


if __name__ == '__main__':
    unittest.main()
