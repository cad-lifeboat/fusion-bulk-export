"""check --json: counts only, the documented keys, exit code matches the text check."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from tests.test_launcher import launcher
from tests.test_manifest_schema import validate

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'docs/check-json.schema.json').read_text(encoding='utf-8'))
SECRET = 'Secret Design'
GOOD_STEP = (b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('X'));\nENDSEC;\nDATA;\n" + b'/* x */\n' * 400
             + b'ENDSEC;\nEND-ISO-10303-21;\n')


class CheckJsonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=SECRET.replace(' ', '_'))
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.entries = []

    def add(self, step=GOOD_STEP, f3d_ok=True):
        n = len(self.entries)
        files = []
        step_path = self.out / ('d%d.step' % n)
        step_path.write_bytes(step)
        f3d = self.out / ('d%d.f3d' % n)
        with zipfile.ZipFile(f3d, 'w') as archive:
            archive.writestr('Manifest.dat', 'x')
            archive.writestr('FusionAssetName[Active]/x', 'x')
        if not f3d_ok:
            f3d.write_bytes(b'not a zip')
        for p in (f3d, step_path):
            files.append(dict(path=p.name, bytes=p.stat().st_size, sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        self.entries.append(dict(name=SECRET, status='done', files=files))
        (self.out / 'manifest.json').write_text(json.dumps(dict(entries=self.entries)))
        return step_path

    def run_check(self, *extra):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = launcher.main(['check', str(self.out), '--json'] + list(extra))
        value = json.loads(stdout.getvalue())  # exactly one object
        validate(value, SCHEMA, SCHEMA)
        self.assertEqual(set(value), set(SCHEMA['properties']))
        self.assertEqual(value['exit_code'], code)
        for text in (stdout.getvalue(), stderr.getvalue()):
            self.assertNotIn(SECRET, text)
            self.assertNotIn(str(self.out), text)
        return code, value

    def test_clean_folder(self):
        self.add()
        code, value = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual((value['files_checked'], value['items_with_problem']), (2, 0))

    def test_note_is_not_a_failure(self):
        self.add()
        self.entries[0]['visible_solid_bodies'] = 2
        self.entries[0]['warnings'] = ['STEP has no bodies (Fusion showed 2)']
        (self.out / 'manifest.json').write_text(json.dumps(dict(entries=self.entries)))
        code, value = self.run_check()
        self.assertEqual((code, value['notes']), (0, 1))

    def test_problem_kinds(self):
        self.add(step=b'junk\n' + GOOD_STEP[14:])               # header missing
        self.add(step=GOOD_STEP[:-30])                           # ending missing
        self.add(f3d_ok=False)                                   # archive does not open
        gone = self.add()
        gone.unlink()                                            # missing
        changed = self.add()
        changed.write_bytes(GOOD_STEP.replace(b'x', b'y', 1))                  # changed
        code, value = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual((value['step_header_bad'], value['step_ending_bad'], value['archives_bad'],
                          value['missing'], value['changed']), (1, 1, 1, 1, 1))

    def test_no_export_record_prints_zeros(self):
        code, value = self.run_check()
        self.assertEqual((code, value['files_checked']), (1, 0))

    def test_names_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            launcher.main(['check', str(self.out), '--json', '--names'])
        self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
