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
            ('missing', '1 file is missing. Run the export again to restore them.', 'file missing'),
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
                self.assertEqual(text.splitlines()[-1], named.splitlines()[-1])
                self.assertIn('"entries"', text.splitlines()[-1])  # the totals line stays for scripts

    def test_ten_thousand_failures_show_five_examples_or_all_with_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entries = [dict(status='done', kind='file', name='Private synthetic name',
                            files=[dict(path='private-%d.pdf' % n)]) for n in range(10000)]
            (root / 'manifest.json').write_text(json.dumps(dict(entries=entries)))
            for names in (False, True):
                code, text = self.run_check(root, names=names)
                self.assertEqual(code, 1)
                self.assertIn('PROBLEM: 10000. 10000 files are missing. Run the export again', text)
                self.assertEqual(text.count(': PROBLEM file missing'), 10000 if names else 5)
                self.assertEqual('9995 more' in text, not names)
                if not names:
                    self.assertLess(len(text), 5000)
                self.assertEqual('Private synthetic name' in text, names)
                totals = autorun.package_checks().check_folder(root)
                self.assertEqual(totals['missing'], 10000)
                self.assertEqual(totals['failed_checks'], 10000)

    def test_recorded_move_checks_new_paths_without_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 1)
            manifest_path = root / 'manifest.json'
            manifest = json.loads(manifest_path.read_text())
            destination = root / 'Private moved folder'
            destination.mkdir()
            for info in manifest['entries'][0]['files']:
                source = root / info['path']
                target = destination / source.name
                source.rename(target)
                info['path'] = target.relative_to(root).as_posix()
            manifest_path.write_text(json.dumps(manifest))
            code, text = self.run_check(root)
            self.assertEqual(code, 0)
            self.assertNotIn('Private', text)
            for info in manifest['entries'][0]['files']:
                self.assertNotIn(info['path'], text)

    def test_hand_moved_file_keeps_failing_with_private_guidance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 1)
            destination = root / 'Private folder'
            destination.mkdir()
            (root / '0.f3d').rename(destination / 'Private design.f3d')
            code, text = self.run_check(root)
            self.assertEqual(code, 1)
            self.assertIn('1 file is missing. Run the export again to restore them.', text)
            self.assertNotIn('Private', text)

    def test_status_describes_older_counts_and_folder_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 1)
            report = dict(counts=dict(done=1, skipped=2, failed=0), found=3,
                          canceled=True, discovery_errors=2, bytes=137884)
            (root / 'autorun-result.json').write_text(json.dumps(report))
            (root / 'index.html').write_text('')
            facts = {}
            text = '\n'.join(autorun.summary(root, facts))
            self.assertIn('Last export: 1 item saved, 2 items skipped, and 0 items failed.', text)
            self.assertIn('Items found: 3', text)
            self.assertIn('Export paused: yes', text)
            self.assertIn('Unreadable folders: 2', text)
            self.assertEqual(facts['counts'], report['counts'])
            self.assertEqual(facts['discovery_errors'], 2)
            self.assertNotIn('discovery_errors:', text)
            self.assertNotIn('Counts: {', text)
            self.assertNotIn(str(root), text)
            self.assertIn('Report: open index.html in the export folder.', text)
