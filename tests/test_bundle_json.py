"""bundle --json: one object of counts and fixed reason codes, no names or paths, exit codes as the text command."""
import contextlib
import io
import json
from pathlib import Path
import re
import unittest

from tests.test_f3z import Base, ROLE_PIN, LINEAGE, f3d_bytes, f3z, ref
from tests.test_launcher import launcher
from tests.test_manifest_schema import validate

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'docs/bundle-json.schema.json').read_text(encoding='utf-8'))
CODES = re.compile(SCHEMA['properties']['reasons']['patternProperties'].popitem()[0])
SECRET = 'Marker Secret'


class BundleJsonTests(Base):
    def run_bundle(self, *extra, out=None):
        out = self.root if out is None else out
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = launcher.main(['bundle', str(out), '--json'] + list(extra))
        value = json.loads(stdout.getvalue())  # exactly one object
        validate(value, SCHEMA, SCHEMA)
        self.assertEqual(set(value), set(SCHEMA['properties']))
        self.assertEqual(value['exit_code'], code)
        for key in value['reasons']:
            self.assertRegex(key, CODES)
        for text in (stdout.getvalue(), stderr.getvalue()):
            self.assertNotIn(str(self.root), text)
            self.assertNotIn(SECRET, text)
            self.assertNotIn('Bracket', text)
        return code, value

    def test_built_then_up_to_date(self):
        self.bracket()
        self.folder.save()
        code, value = self.run_bundle()
        self.assertEqual((code, value['assemblies'], value['built'], value['up_to_date'], value['not_built']),
                         (0, 1, 1, 0, 0))
        self.assertEqual((value['reasons'], value['error'], value['stopped']), ({}, None, False))
        code, value = self.run_bundle()
        self.assertEqual((code, value['built'], value['up_to_date']), (0, 0, 1))

    def test_not_built_with_reason_code(self):
        self.folder.design('asm', SECRET, references=[ref('gone', SECRET)])
        self.folder.save()
        code, value = self.run_bundle()
        self.assertEqual((code, value['built'], value['not_built']), (0, 0, 1))
        self.assertEqual(value['reasons'], {'child_version_missing': 1})

    def test_every_reason_has_a_code(self):
        for reason in (f3z.NO_ARCHIVE, f3z.ARCHIVE_CHANGED, f3z.NO_LINKS, f3z.CHILD_MISSING, f3z.OUT_OF_DATE,
                       f3z.CHILD_CHANGED, f3z.INVALID_ARCHIVE, f3z.TAKEN, f3z.EDITED,
                       f3z.CHILD_VERSION_MISSING % 3, f3z.NOT_WRITTEN % SECRET):
            self.assertRegex(f3z.reason_code(reason), CODES)
            self.assertNotEqual(f3z.reason_code(reason), 'other')
        self.assertEqual(f3z.reason_code(SECRET), 'other')

    def test_damaged_manifest(self):
        (self.root / 'manifest.json').write_text('{ not json ' + SECRET)
        code, value = self.run_bundle()
        self.assertEqual((code, value['error'], value['built']), (1, 'unknown_manifest', 0))

    def test_missing_folder(self):
        code, value = self.run_bundle(out=self.root / SECRET)
        self.assertEqual((code, value['error'], value['assemblies']), (1, 'no_export_record', 0))

    def test_no_name_appears(self):
        pin = self.folder.design('pin', SECRET)
        data = f3d_bytes([(ROLE_PIN, LINEAGE + 'pin', 1, SECRET)], 'asm')
        self.folder.design('asm', SECRET + ' Assembly', data=data, references=[ref('pin', SECRET)])
        self.folder.design('lost', SECRET + ' Lost', references=[ref('gone', SECRET)])
        self.folder.save()
        self.assertIn('manifest.json', [p.name for p in self.root.iterdir()])
        _, value = self.run_bundle()
        self.assertEqual((value['built'], value['not_built']), (1, 1))
        self.assertTrue(pin)
        self.assertNotIn(SECRET, json.dumps(value))


if __name__ == '__main__':
    unittest.main()
