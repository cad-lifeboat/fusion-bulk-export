"""Resume synthetic exports actually written by the five historical release tags.

The ZIPs contain only manifests and synthetic payloads from each tag's fake adsk.
Run histories and logs are omitted; file records retain their historical fields.
No git checkout, tags, or Fusion installation is needed in CI.
"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
import zipfile

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter
from fusion_bulk_export import report
from tests.test_launcher import launcher


class OldExportsTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)

    def test_resume_historical_exports(self):
        for version in ('v0.4.0', 'v0.5.0', 'v0.6.0', 'v0.7.0', 'v0.7.1'):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with zipfile.ZipFile(Path(__file__).parent / 'fixtures' / 'old_exports' / (version + '.zip')) as archive:
                    archive.extractall(root)
                manifest = json.loads((root / 'manifest.json').read_text())
                paths = [f['path'] for e in manifest['entries'] for f in
                         e['files'] + ([e['thumbnail']] if e.get('thumbnail') else [])]
                before = {path: (root / path).read_bytes() for path in paths}
                files = [fake.File('Part', 'a'), fake.File('Sheet.pdf', 'pdf', extension='pdf')]
                child = fake.File('Child', 'b')
                data = fake.data(files, [fake.folder('Nested', files=[child])])
                app = NS(documents=fake.Documents())
                for _ in range(2):
                    # Reading the historical folder must work even before its first resume.
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(launcher.main(['status', str(root)]), 0)
                        self.assertEqual(launcher.main(['check', str(root)]), 0)
                    exporter = Exporter(root, FusionAdapter(app))
                    report.write(exporter)
                    with patch.object(app.documents, 'open', side_effect=AssertionError('finished design reopened')):
                        counts = exporter.run(data)
                    self.assertEqual(counts['exported'], 0)
                    self.assertEqual(counts['up_to_date'], 2)
                    self.assertEqual(counts['files'], 0)
                    self.assertEqual(counts['files_up_to_date'], 1)
                    self.assertEqual(counts['failed'], 0)
                    report.write(exporter, counts)
                    self.assertTrue((root / 'index.html').is_file())
                    self.assertTrue((root / 'index.csv').is_file())
                    self.assertEqual(before, {path: (root / path).read_bytes() for path in paths})
                    self.assertFalse((root / 'Older versions').exists())
                self.assertFalse(files[1].downloads)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(launcher.main(['status', str(root), '--json']), 0)
                    self.assertEqual(launcher.main(['check', str(root)]), 0)
