"""Parallel checks must preserve serial diagnostics, order, and totals."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.check_fixture import build
from scripts import autorun


class ParallelCheckTests(unittest.TestCase):
    def test_output_matches_serial(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 40)
            # Missing, changed, invalid archive, STEP note, and non-done entries.
            (root / '0.step').rename(root / 'missing.step')
            (root / '1.f3d').write_bytes(b'broken')
            (root / '17.step').write_bytes(b'ISO-10303-21;\nEND-ISO-10303-21;\n')
            manifest = json.loads((root / 'manifest.json').read_text())
            manifest['entries'].extend(dict(status=s) for s in
                                       ('failed', 'skipped', 'unsupported', 'moved', 'removed'))
            manifest['tool_libraries'] = [dict(status='failed', kind='tool_library')]
            (root / 'manifest.json').write_text(json.dumps(manifest))
            checks = autorun.package_checks()
            original = checks.check_folder
            for strict in (False, True):
                for names in (False, True):
                    results = []
                    for workers in (1, 2, 8):
                        stream = io.StringIO()
                        with patch.object(checks, 'check_folder',
                                          side_effect=lambda *a, **kw: original(*a, workers=workers, **kw)):
                            with contextlib.redirect_stdout(stream):
                                code = autorun.check(root, names=names, strict=strict)
                        results.append((code, stream.getvalue()))
                    self.assertEqual(results[0], results[1])
                    self.assertEqual(results[0], results[2])
