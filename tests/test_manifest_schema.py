"""manifest.json names its documented schema (schema_id) and who wrote it (exporter) on every
write; a folder without them (older versions) reads as cad-export-manifest/1, and one naming a
schema this version does not know is refused, never guessed at."""
import json
import re
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

from tests import fake_adsk as fake
from fusion_bulk_export import checks
from fusion_bulk_export.core import Exporter

fake.install()
from fusion_bulk_export import fusion  # noqa: E402
from fusion_bulk_export.fusion import FusionAdapter  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def validate(value, rule, schema, path='$'):
    """Validate the vocabulary used by the contract, including writer field coverage.

    Readers allow additive fields; this test deliberately rejects undocumented writer fields.
    """
    if '$ref' in rule:
        return validate(value, schema['$defs'][rule['$ref'].split('/')[-1]], schema, path)
    if 'allOf' in rule:
        merged = dict(rule)
        merged.pop('allOf')
        merged['properties'] = dict(rule.get('properties', {}))
        merged['required'] = list(rule.get('required', []))
        for part in rule['allOf']:
            inherited = schema['$defs'][part['$ref'].split('/')[-1]]
            merged['properties'].update(inherited['properties'])
            merged['required'].extend(inherited.get('required', []))
        return validate(value, merged, schema, path)
    for keyword in ('oneOf', 'anyOf'):
        if keyword in rule:
            matches = 0
            for part in rule[keyword]:
                try:
                    validate(value, part, schema, path)
                    matches += 1
                except AssertionError:
                    pass
            assert matches == 1 if keyword == 'oneOf' else matches > 0, path
    if 'not' in rule:
        try:
            validate(value, rule['not'], schema, path)
        except AssertionError:
            pass
        else:
            raise AssertionError(path + ': forbidden value')
    types = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
             'string': lambda v: isinstance(v, str), 'integer': lambda v: type(v) is int,
             'number': lambda v: type(v) in (int, float), 'boolean': lambda v: type(v) is bool,
             'null': lambda v: v is None}
    if 'type' in rule:
        allowed = rule['type'] if isinstance(rule['type'], list) else [rule['type']]
        assert any(types[t](value) for t in allowed), path + ': type'
    if 'const' in rule:
        assert value == rule['const'], path + ': const'
    if 'enum' in rule:
        assert value in rule['enum'], path + ': enum'
    if isinstance(value, dict):
        assert set(rule.get('required', [])) <= set(value), path + ': required'
        if 'properties' in rule:
            # allOf may contribute inherited fields.
            known = set(rule['properties'])
            for part in rule.get('allOf', []):
                known.update(schema['$defs'][part['$ref'].split('/')[-1]]['properties'])
            assert set(value) <= known, path + ': undocumented ' + str(set(value) - known)
            for key, child in value.items():
                if key in rule['properties']:
                    validate(child, rule['properties'][key], schema, path + '.' + key)
        if isinstance(rule.get('additionalProperties'), dict):
            for key, child in value.items():
                if key not in rule.get('properties', {}):
                    validate(child, rule['additionalProperties'], schema, path + '.' + key)
    if isinstance(value, list):
        assert len(value) >= rule.get('minItems', 0), path
        for i, child in enumerate(value):
            validate(child, rule.get('items', {}), schema, path + '[%d]' % i)
    if isinstance(value, str):
        assert len(value) >= rule.get('minLength', 0), path
        if 'pattern' in rule:
            assert re.search(rule['pattern'], value), path
    if type(value) in (int, float) and 'minimum' in rule:
        assert value >= rule['minimum'], path


class ManifestSchemaTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.adapter = FusionAdapter(NS(documents=fake.Documents()))

    def manifest(self):
        return json.loads((self.root / 'manifest.json').read_bytes().decode('utf-8'))

    def test_representative_export_matches_contract(self):
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        assembly = fake.File('Assembly', 'assembly', references=1)
        part = assembly.childReferences.items[0]
        broken = fake.File('Failed', 'failed')
        broken.open_error = RuntimeError('Synthetic failure')
        missing = fake.File('Missing assembly', 'missing', references=1)
        libraries = fake.ToolLibraries({'LocalLibraryLocation': {'Tools': fake.ToolLibrary(2)}})
        for version in (3, 4):
            assembly.versionNumber = version
            part.versionNumber = version
            exporter = Exporter(self.root, self.adapter)
            exporter.cam = fake.cam_module(libraries)
            exporter.run(fake.data([part, assembly, missing, broken, fake.File('Upload', 'upload', extension='pdf')]),
                         tool_libraries=True, f3z_bundles=True)
        manifest = self.manifest()
        self.assertTrue(any(e.get('f3z') for e in manifest['entries']))
        self.assertTrue(any(e.get('f3z_not_built') for e in manifest['entries']))
        self.assertTrue(any(e['status'] == 'moved' for e in manifest['entries']))
        self.assertTrue(any(e['status'] == 'failed' for e in manifest['entries']))
        self.assertTrue(manifest['tool_libraries'])
        validate(manifest, schema, schema)

    def test_drawings_and_extra_formats_match_contract(self):
        import os
        import socket
        import time
        from unittest.mock import patch
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        real_execute = fake.Manager.execute

        def ok(_, path):
            return path

        class Options(str):
            """A path that takes the settings Fusion's mesh options have."""

        def mesh(_, geometry, path):
            return Options(path)

        def refused(_, path):
            raise RuntimeError('3 : Cannot execute the export operation to create the file in the format '
                               'specified by the ExportOptions as the user is restricted.')

        def execute(manager, options):
            path = str(options)
            if path.endswith('.3mf'):
                return False  # Fusion wrote no 3MF file
            if path.endswith('.obj'):
                Path(path[:-4] + '.mtl').write_text('newmtl Steel\n')
                Path(path).write_text('# obj\nmtllib %s\nv 0 0 0\n' % Path(path[:-4] + '.mtl').name)
                return True
            if path.endswith(('.igs', '.sat', '.stl', '.usdz')):
                Path(path).write_bytes(b'synthetic ' + path[-4:].encode())
                return True
            return real_execute(manager, options)

        design = fake.File('Part', 'part')
        done = fake.File(extension='f2d')
        done.drawing_delay = 1
        crashed = fake.File('Crashed drawing', 'crashed', extension='f2d')
        crashed.drawing_delay = 1
        crashed.drawing_crash = True
        formats = ['iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'usd']
        with patch.object(fake.Manager, 'createIGESExportOptions', ok, create=True), \
                patch.object(fake.Manager, 'createSATExportOptions', ok, create=True), \
                patch.object(fake.Manager, 'createSMTExportOptions', refused, create=True), \
                patch.object(fake.Manager, 'createSTLExportOptions', mesh, create=True), \
                patch.object(fake.Manager, 'createC3MFExportOptions', mesh, create=True), \
                patch.object(fake.Manager, 'createOBJExportOptions', mesh, create=True), \
                patch.object(fake.Manager, 'execute', execute), \
                patch.object(fusion.adsk, 'doEvents', fake.do_events), \
                patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0), \
                patch.object(fusion.adsk.fusion, 'MeshRefinementSettings', NS(MeshRefinementMedium=1), create=True), \
                patch.object(fusion.time, 'sleep', lambda _: None):
            # (no USD factory: this Fusion has no USD export)
            exporter = Exporter(self.root, self.adapter)
            exporter.drawings = True  # drawing export is off by default
            exporter.run(fake.data([design, done]), design_formats=formats)
            # Fusion dies while exporting a drawing: only the pending record is left behind.
            exporter = Exporter(self.root, self.adapter)
            exporter.drawings = True
            with self.assertRaises(fake.FusionCrashed):
                exporter.run(fake.data([crashed]))
            (self.root / 'export.lock').write_text(json.dumps(dict(
                pid=os.getpid() + 1, host=socket.gethostname(), started=time.time() - 60)))
            with patch('fusion_bulk_export.lock.process_alive', return_value=False):
                exporter = Exporter(self.root, self.adapter)
                exporter.drawings = True
                exporter.run(fake.data([design, done, crashed]), design_formats=formats)
        manifest = self.manifest()
        by_kind = {}
        for entry in manifest['entries']:
            by_kind.setdefault(entry['kind'], []).append(entry)
        entry = by_kind['design'][0]
        self.assertEqual({f['role'] for f in entry['files']},
                         {'archive', 'step', 'iges', 'sat', 'stl', 'obj', 'obj_material'})
        self.assertEqual(entry['unavailable_formats'], ['usd'])
        self.assertEqual(entry['format_errors'], {
            'smt': "Your Fusion license doesn't include SMT export.", '3mf': 'Fusion wrote no 3MF file'})
        drawings = {e['name']: e for e in by_kind['drawing']}
        finished = drawings[done.name]
        self.assertEqual(finished['status'], 'done')
        self.assertEqual({f['role'] for f in finished['files']}, {'dxf', 'dwg', 'pdf', 'thumbnail'})
        self.assertIsInstance(finished['open_seconds'], float)
        self.assertEqual(finished['unavailable_formats'], [])
        lost = drawings['Crashed drawing']
        self.assertEqual(lost['status'], 'crashed')
        self.assertTrue(lost['error'])
        counts = manifest['runs'][-1]['counts']
        self.assertEqual(counts['drawings_up_to_date'], 1)
        self.assertEqual(manifest['runs'][0]['drawing_formats'], ['dxf', 'dwg', 'pdf'])
        validate(manifest, schema, schema)

    def test_a_fusion_without_dxf_and_dwg_is_documented(self):
        from unittest.mock import patch
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        old = fake.File(extension='f2d')
        old.drawing_delay = 1
        old.old_drawing_api = True
        with patch.object(fusion.adsk, 'doEvents', fake.do_events), \
                patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0), \
                patch.object(fusion.time, 'sleep', lambda _: None):
            exporter = Exporter(self.root, self.adapter)
            exporter.drawings = True
            exporter.drawing_formats = ['dxf', 'pdf']
            exporter.run(fake.data([old]))
        manifest = self.manifest()
        entry = manifest['entries'][0]
        self.assertEqual(entry['unavailable_formats'], ['dxf'])
        self.assertTrue(entry['format_note'])
        self.assertEqual(manifest['runs'][-1]['drawing_formats'], ['dxf', 'pdf'])
        validate(manifest, schema, schema)

    def test_bundle_member_links_are_optional_lists_of_names(self):
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        rule = schema['$defs']['bundleMember']
        member = dict(name='Assembly.f3d', id='assembly', sha256='a' * 64)
        validate(member, rule, schema)  # Bundles written before links were recorded.
        for links in ([], ['Part.f3d']):
            validate(dict(member, links=links), rule, schema)
        for links in ('Part.f3d', [None], [42]):
            with self.assertRaises(AssertionError):
                validate(dict(member, links=links), rule, schema)

    def test_history_records_match_contract(self):
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        for extra in ({'built': '2026-01-01T00:00:00+00:00', 'kept_as': 'Assembly old.f3z'},
                      {'exported': None, 'left': 'File changed on disk'},
                      {'removed': '2026-01-01T00:00:00+00:00'}):
            record = dict(path='Assembly.f3z', bytes=12, sha256='a' * 64,
                          date='2026-01-02T00:00:00+00:00', **extra)
            validate(record, schema['$defs']['olderFile'], schema)

    def test_markdown_contract_tables_match_schema(self):
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text())
        text = (ROOT / 'docs/manifest-schema.md').read_text()
        for name, rule in [('manifest', schema)] + list(schema['$defs'].items()):
            if 'properties' not in rule:
                continue
            marker = '<!-- contract: ' + name + ' -->'
            self.assertIn(marker, text)
            table = text.split(marker, 1)[1].split('<!-- /contract -->', 1)[0]
            fields = re.findall(r'^\| `([^`]+)` \|', table, re.M)
            self.assertEqual(set(fields), set(rule['properties']), name)
            required = set(re.findall(r'^\| `([^`]+)` \|[^|]*\| required \|', table, re.M))
            self.assertEqual(required, set(rule.get('required', [])), name)

    def test_every_write_names_schema_and_exporter_first(self):
        Exporter(self.root, self.adapter).run(fake.data([fake.File('Part', 'part')]))
        manifest = self.manifest()
        version = json.loads((ROOT / 'FusionBulkExport' / 'FusionBulkExport.manifest').read_bytes())['version']
        self.assertEqual(list(manifest)[:3], ['schema', 'schema_id', 'exporter'])
        self.assertEqual(manifest['schema_id'], 'cad-export-manifest/1')
        self.assertEqual(manifest['exporter'], dict(name='fusion-bulk-export', version=version))

    def test_a_folder_without_schema_id_is_read_and_stamped(self):
        Exporter(self.root, self.adapter).run(fake.data([fake.File('Part', 'part')]))
        old = self.manifest()
        del old['schema_id'], old['exporter']
        (self.root / 'manifest.json').write_bytes(json.dumps(old).encode('utf-8'))
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)
        counts = Exporter(self.root, self.adapter).run(fake.data([fake.File('Part', 'part')]))
        self.assertEqual(counts['up_to_date'], 1)
        self.assertEqual(self.manifest()['schema_id'], 'cad-export-manifest/1')

    def test_an_unknown_schema_id_is_refused_by_every_reader(self):
        (self.root / 'manifest.json').write_bytes(json.dumps(
            dict(schema=2, schema_id='cad-export-manifest/2', runs=[], entries=[])).encode('utf-8'))
        with self.assertRaises(checks.UnknownSchema):
            Exporter(self.root, self.adapter)
        with self.assertRaises(checks.UnknownSchema):
            checks.check_folder(self.root)
        from fusion_bulk_export import f3z
        with self.assertRaises(ValueError):
            f3z.bundle_folder(self.root)
        self.assertFalse((self.root / 'export.lock').exists())

    def test_the_bundle_command_stamps_too(self):
        Exporter(self.root, self.adapter).run(fake.data([fake.File('Part', 'part')]))
        old = self.manifest()
        del old['schema_id'], old['exporter']
        (self.root / 'manifest.json').write_bytes(json.dumps(old).encode('utf-8'))
        from fusion_bulk_export import f3z
        f3z.bundle_folder(self.root)
        self.assertEqual(self.manifest()['exporter']['name'], 'fusion-bulk-export')

    def test_check_command_reports_an_unknown_schema_in_one_line(self):
        import contextlib
        import importlib.util
        import io
        spec = importlib.util.spec_from_file_location('launcher_for_schema', ROOT / 'scripts' / 'autorun.py')
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        (self.root / 'manifest.json').write_bytes(json.dumps(
            dict(schema=2, schema_id='cad-export-manifest/9', runs=[], entries=[])).encode('utf-8'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(launcher.check(self.root), 1)
        self.assertIn('Use a newer version of Fusion Bulk Export.', out.getvalue())


if __name__ == '__main__':
    unittest.main()
