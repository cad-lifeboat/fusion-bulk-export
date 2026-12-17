"""Optional formats preserve the verified primary files on resume."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import core, fusion


class DesignFormatsTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.adapter = fusion.FusionAdapter(NS(documents=fake.Documents()))
        self.file = fake.File('Part', 'part')

    def run_export(self, formats=None):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.run(fake.data([self.file]), design_formats=formats or [])
        return max(json.loads((self.root / 'manifest.json').read_text())['entries'], key=lambda e: e['version'])

    def test_default_none(self):
        self.assertEqual(core.Exporter(self.root, self.adapter).design_formats, [])
        self.assertEqual({f['role'] for f in self.run_export()['files']}, {'archive', 'step'})

    def test_unavailable_still_done(self):
        entry = self.run_export(['iges'])
        self.assertEqual(entry['status'], 'done')
        self.assertEqual(entry['unavailable_formats'], ['iges'])

    def test_add_later_only_writes_missing_format(self):
        first = self.run_export()
        times = {f['path']: (self.root / f['path']).stat().st_mtime_ns for f in first['files']}
        with patch.object(fake.Manager, 'createIGESExportOptions', lambda _, path: path, create=True):
            entry = self.run_export(['iges'])
        self.assertIn('iges', {f['role'] for f in entry['files']})
        for path, stamp in times.items():
            self.assertEqual((self.root / path).stat().st_mtime_ns, stamp)

    def test_failure_kept_until_the_design_is_exported_again(self):
        def fail(*args):
            raise RuntimeError('Synthetic format failure')
        with patch.object(fake.Manager, 'createIGESExportOptions', fail, create=True):
            entry = self.run_export(['iges'])
        self.assertEqual(entry['status'], 'done')
        self.assertIn('iges', entry['format_errors'])
        # A plain second run does not open the design again only for that format.
        with patch.object(fake.Manager, 'createIGESExportOptions', lambda _, path: path, create=True):
            exporter = core.Exporter(self.root, self.adapter)
            exporter.run(fake.data([self.file]), design_formats=['iges'])
        self.assertEqual(exporter.run_info['counts']['up_to_date'], 1)
        # A newer version is exported, and the format with it.
        self.file.versionNumber += 1
        with patch.object(fake.Manager, 'createIGESExportOptions', lambda _, path: path, create=True):
            entry = self.run_export(['iges'])
        self.assertEqual(entry['format_errors'], {})
        self.assertIn('iges', {f['role'] for f in entry['files']})

    def test_license_refusal_is_plain_and_asked_once_per_run(self):
        calls = []
        def refused(_, path):
            calls.append(path)
            raise RuntimeError('3 : Cannot execute the export operation to create the file in the format '
                               'specified by the ExportOptions as the user is restricted.')
        other = fake.File('Other', 'other')
        with patch.object(fake.Manager, 'createIGESExportOptions', refused, create=True):
            exporter = core.Exporter(self.root, fusion.FusionAdapter(NS(documents=fake.Documents())))
            exporter.run(fake.data([self.file, other]), design_formats=['iges'])
        self.assertEqual(len(calls), 1)
        entries = json.loads((self.root / 'manifest.json').read_text())['entries']
        for entry in entries:
            self.assertEqual(entry['status'], 'done')
            self.assertEqual(entry['format_errors'], {'iges': "Your Fusion license doesn't include IGES export."})
        from fusion_bulk_export import report
        notes = [row['note'] for row in report.items({'entries': entries}, {})]
        self.assertIn("Not saved as IGES: Your Fusion license doesn't include IGES export.", notes)

    def test_format_that_writes_nothing_is_reported(self):
        real_execute = fake.Manager.execute
        for returned in (False, True):  # export returns false / claims success but writes no file
            with self.subTest(returned=returned):
                self.setUp()
                def execute(manager, options):
                    if str(options).endswith('.usdz'):
                        return returned
                    return real_execute(manager, options)
                with patch.object(fake.Manager, 'createUSDExportOptions', lambda _, path: path, create=True), \
                        patch.object(fake.Manager, 'execute', execute):
                    entry = self.run_export(['usd'])
                self.assertEqual(entry['status'], 'done')
                self.assertNotIn('usd', {f['role'] for f in entry['files']})
                self.assertEqual(entry['format_errors'], {'usd': 'Fusion wrote no USD file'})
                from fusion_bulk_export import report
                row = report.items({'entries': [entry]}, {})[0]
                self.assertEqual(row['note'], 'Not saved as USD: Fusion wrote no USD file')

    def test_obj_material_file_is_placed_and_named(self):
        def obj_options(_, geometry, path):
            return path
        real_execute = fake.Manager.execute
        def execute(manager, options):
            path = str(options)
            if path.endswith('.obj'):
                mtl = path[:-4] + '.mtl'
                Path(mtl).write_text('newmtl Steel\n')
                Path(path).write_text('# obj\nmtllib %s\nv 0 0 0\n' % Path(mtl).name)
                return True
            return real_execute(manager, options)
        with patch.object(fake.Manager, 'createOBJExportOptions', obj_options, create=True), \
                patch.object(fake.Manager, 'execute', execute):
            entry = self.run_export(['obj'])
        roles = {f['role']: f['path'] for f in entry['files']}
        self.assertEqual(roles['obj_material'], roles['obj'][:-4] + '.mtl')
        text = (self.root / roles['obj']).read_text()
        self.assertIn('mtllib %s\n' % Path(roles['obj_material']).name, text)
        self.assertEqual((self.root / roles['obj_material']).read_text(), 'newmtl Steel\n')

    def test_second_run_with_same_formats_is_up_to_date(self):
        with patch.object(fake.Manager, 'createIGESExportOptions', lambda _, path: path, create=True):
            self.run_export(['iges'])
            exporter = core.Exporter(self.root, self.adapter)
            exporter.run(fake.data([self.file]), design_formats=['iges'])
        self.assertEqual(exporter.run_info['counts']['up_to_date'], 1)
        self.assertEqual(exporter.run_info['counts']['exported'], 0)

    def test_older_versions_move_includes_extras(self):
        with patch.object(fake.Manager, 'createIGESExportOptions', lambda _, path: path, create=True):
            self.run_export(['iges'])
            self.file.versionNumber += 1
            self.run_export(['iges'])
        self.assertEqual(len(list((self.root / 'Older versions').rglob('*.igs'))), 1)

    def test_cli_validation(self):
        import importlib.util
        import argparse
        spec = importlib.util.spec_from_file_location('extra_cli', Path(__file__).parents[1] / 'scripts' / 'autorun.py')
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        self.assertEqual(cli.design_formats('iges,stl,iges'), ['iges', 'stl'])
        with self.assertRaises(argparse.ArgumentTypeError):
            cli.design_formats('unknown')

    def test_reserved_extensions_and_roles(self):
        from fusion_bulk_export.names import design_suffixes
        for extension, role in (('igs', 'iges'), ('sat', 'sat'), ('smt', 'smt'),
                                ('stl', 'stl'), ('3mf', '3mf'), ('obj', 'obj'), ('usdz', 'usd')):
            self.assertIn(' v1.' + extension, design_suffixes(1))
            self.assertEqual(core.design_role('Part.' + extension), role)

    def test_job_validation(self):
        from fusion_bulk_export import autorun
        self.assertEqual(autorun.check_settings({'design_formats': ['iges']})[1].design_formats, ['iges'])
        for value in ('iges', ['unknown'], [None]):
            with self.assertRaises(ValueError):
                autorun.check_settings({'design_formats': value})
