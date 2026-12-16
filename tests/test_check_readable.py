"""Grouped check output stays private and bounded on large failed exports."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts import autorun
from tests.check_fixture import build


class ReadableCheckTests(unittest.TestCase):
    def run_check(self, root, names=False):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = autorun.check(root, names=names)
        return code, stream.getvalue()

    def test_each_failure_has_guidance_and_preserves_totals(self):
        cases = (
            ('missing', 'Files are missing.', 'file missing'),
            ('changed', 'Files changed after export.', 'file changed'),
            ('archive', 'Archives are damaged.', 'archive is not a zip'),
            ('ending', 'STEP files have no ending', 'STEP truncated'),
        )
        for kind, sentence, diagnostic in cases:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                root = build(Path(folder), 1)
                manifest = json.loads((root / 'manifest.json').read_text())
                manifest['entries'][0]['name'] = 'Private synthetic name'
                if kind == 'missing':
                    manifest['entries'][0]['files'][0]['path'] = 'private-missing.f3d'
                elif kind == 'changed':
                    manifest['entries'][0]['files'][0]['sha256'] = 'wrong'
                elif kind == 'archive':
                    (root / '0.f3d').write_bytes(b'broken')
                else:
                    path = root / '0.step'
                    path.write_bytes(path.read_bytes().replace(b'END-ISO-10303-21;', b''))
                (root / 'manifest.json').write_text(json.dumps(manifest))
                code, text = self.run_check(root)
                self.assertEqual(code, 1)
                self.assertIn(sentence, text)
                self.assertIn(diagnostic, text)
                self.assertNotIn('Private synthetic name', text)
                self.assertNotIn('private-missing', text)
                named_code, named = self.run_check(root, names=True)
                self.assertEqual(named_code, code)
                self.assertIn('Private synthetic name', named)
                self.assertEqual(json.loads(text.splitlines()[-1]),
                                 json.loads(named.splitlines()[-1]))

    def test_ten_thousand_failures_show_five_examples_or_all_with_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entries = [dict(status='done', kind='file', name='Private synthetic name',
                            files=[dict(path='private-%d.pdf' % n)]) for n in range(10000)]
            (root / 'manifest.json').write_text(json.dumps(dict(entries=entries)))
            for names in (False, True):
                code, text = self.run_check(root, names=names)
                self.assertEqual(code, 1)
                self.assertIn('PROBLEM: 10000. Files are missing.', text)
                self.assertEqual(text.count(': PROBLEM file missing'), 10000 if names else 5)
                self.assertEqual('9995 more' in text, not names)
                if not names:
                    self.assertLess(len(text), 5000)
                self.assertEqual('Private synthetic name' in text, names)
                totals = json.loads(text.splitlines()[-1])
                self.assertEqual(totals['missing'], 10000)
                self.assertEqual(totals['failed_checks'], 10000)
