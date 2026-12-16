"""scripts/verify-export.py and `autorun.py check` give the same answer for one folder."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from scripts import autorun
from tests.test_verify import STEP

SCRIPTS = Path(__file__).parent.parent / 'scripts'
spec = importlib.util.spec_from_file_location('verify_export', SCRIPTS / 'verify-export.py')
verify_export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_export)

GOOD_DXF = b'  0\r\nSECTION\r\n  2\r\nHEADER\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n'
GOOD_STL = b'solid x\nendsolid x\n'


class ParityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, data):
        (self.root / name).write_bytes(data)
        return dict(path=name, bytes=len(data))

    def design(self, name, step, extra):
        with zipfile.ZipFile(self.root / (name + '.f3d'), 'w') as out:
            out.writestr('Manifest.dat', 'x')
            out.writestr('FusionAssetName[Active]/x', 'x')
        archive = dict(path=name + '.f3d', role='archive')
        files = [archive, dict(self.write(name + '.step', step), role='step')] + extra
        return dict(id=name, name='Secret ' + name, status='done', visible_solid_bodies=2, files=files)

    def build(self):
        entries = [
            self.design('good', STEP.encode(), [dict(self.write('good.stl', GOOD_STL), role='stl')]),
            self.design('cut', STEP.encode()[:100], [
                dict(self.write('cut.stl', b'solid x\nfacet'), role='stl'),
                dict(self.write('cut.obj', b'mtllib cut.mtl\nv 0 0 0\n'), role='obj')]),
        ]
        good = dict(id='gd', name='Secret good drawing', kind='drawing', status='done',
                    files=[dict(self.write('g.dxf', GOOD_DXF), role='dxf')])
        broken = dict(id='bd', name='Secret broken drawing', kind='drawing', status='done',
                      files=[dict(self.write('b.pdf', b'%PDF-1.7\n' + b'x' * 3000), role='pdf')])
        (self.root / 'manifest.json').write_text(json.dumps(dict(entries=entries + [good, broken])))

    def run_tool(self, script, *args):
        done = subprocess.run([sys.executable, '-I', str(SCRIPTS / script), *args],
                              capture_output=True, text=True, timeout=120)
        return done.returncode, done.stdout

    @staticmethod
    def problems(text):
        return sorted(line for line in text.splitlines() if 'PROBLEM' in line or 'NOTE' in line)

    def both(self, *flags):
        old = self.run_tool('verify-export.py', str(self.root), *flags)
        new = self.run_tool('autorun.py', 'check', str(self.root), *flags)
        return old, new

    def both_in_process(self):
        # Exercise every matrix case through both real entry functions. The other
        # parity tests still launch isolated interpreters to cover CLI wiring.
        answers = []
        for main, args in ((verify_export.main, [str(self.root)]),
                           (autorun.main, ['check', str(self.root)])):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = main(args)
            answers.append((code, stream.getvalue()))
        return answers

    def test_synthetic_folder_matrix(self):
        # Each case starts with one complete design. Record hashes as well as sizes
        # so a same-size edit must be detected independently of format validity.
        cases = (
            ('clean', 0, 0, 0, 0),
            ('missing_file', 1, 1, 0, 1),
            ('changed_file', 1, 0, 1, 1),
            ('truncated_step', 1, 0, 0, 1),
            ('bad_zip', 1, 0, 0, 1),
            ('extra_file', 0, 0, 0, 0),
            ('missing_manifest', 1, None, None, None),
        )
        parent = self.root
        for case, exit_code, missing, changed, failed_checks in cases:
            with self.subTest(case=case):
                self.root = parent / case
                self.root.mkdir()
                entry = self.design('part', STEP.encode(), [])
                if case == 'truncated_step':
                    (self.root / 'part.step').write_bytes(STEP.encode()[:100])
                elif case == 'bad_zip':
                    (self.root / 'part.f3d').write_bytes(b'PK truncated archive')
                for info in entry['files']:
                    data = (self.root / info['path']).read_bytes()
                    info.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                if case == 'missing_file':
                    entry['files'][0]['path'] = 'absent.f3d'
                elif case == 'changed_file':
                    # Keep the STEP valid and the size unchanged.
                    path = self.root / 'part.step'
                    path.write_bytes(path.read_bytes().replace(b'padding', b'changed'))
                elif case == 'extra_file':
                    self.write('untracked.txt', b'not part of the export')
                if case != 'missing_manifest':
                    (self.root / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))

                old, new = self.both_in_process()
                self.assertEqual(old, new)  # verdict, diagnostics, counts, and exit status
                code, text = old
                self.assertEqual(code, exit_code, text)
                if case == 'missing_manifest':
                    self.assertIn('Nothing to check: no export record found', text)
                    continue
                totals = autorun.package_checks().check_folder(self.root)
                self.assertEqual(totals['done'], 1)
                self.assertEqual(totals['missing'], missing)
                self.assertEqual(totals['changed'], changed)
                self.assertEqual(totals['failed_checks'], failed_checks)
                self.assertEqual('PROBLEM' in text, bool(failed_checks))
                self.assertEqual(totals['step_ok'], int(case != 'truncated_step'))
        self.root = parent

    def test_same_problems_totals_and_exit_code(self):
        self.build()
        (old_code, old_text), (new_code, new_text) = self.both()
        self.assertEqual(old_code, 1, old_text)
        self.assertEqual(old_code, new_code)
        self.assertEqual(self.problems(old_text), self.problems(new_text))
        self.assertEqual(old_text, new_text)
        found = '\n'.join(self.problems(old_text))
        for expected in ('STL truncated', 'OBJ material file missing', 'STEP'):
            self.assertIn(expected, found)
        totals = autorun.package_checks().check_folder(self.root)
        self.assertEqual(totals['drawings_bad'], 1)
        self.assertEqual(totals['formats_bad'], 2)
        self.assertIn('1 readable file in other formats', old_text)
        self.assertNotIn('Secret', old_text)

    def test_names_flag_behaves_the_same(self):
        self.build()
        old, new = self.both('--names')
        self.assertEqual(old, new)
        self.assertIn('Secret cut', old[1])
        self.assertNotIn('Secret good', old[1])  # only items with a problem are named

    def test_strict_flag_behaves_the_same(self):
        self.build()
        self.assertEqual(*self.both('--strict'))

    def test_clean_folder_and_missing_manifest_exit_the_same(self):
        self.assertEqual(*self.both())
        (self.root / 'manifest.json').write_text('{"entries":[]}')
        old, new = self.both()
        self.assertEqual(old, new)
        self.assertEqual(old[0], 0)


if __name__ == '__main__':
    unittest.main()
