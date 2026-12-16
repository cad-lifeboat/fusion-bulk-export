"""Private synthetic markers must stay out of both command-line streams."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import autorun
from tests.check_fixture import build


MARKER = 'PrivateHubProjectFolderDesignMarker_7391'


class OutputPrivacyTests(unittest.TestCase):
    def command(self, root, command, *options):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = autorun.main([command, str(root), *options])
        text = out.getvalue() + err.getvalue()
        if '--names' not in options:
            self.assertNotIn(MARKER, text)
        return code, text

    def test_check_outcomes(self):
        for outcome in ('missing', 'changed', 'archive', 'step', 'failed', 'skipped',
                        'unsupported', 'crashed', 'moved', 'removed', 'bundle', 'bundle_missing', 'library'):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as folder:
                root = build(Path(folder) / MARKER, 1)
                manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
                entry = manifest['entries'][0]
                entry.update(name=MARKER, hub=MARKER, project=MARKER, folder=[MARKER],
                             error=MARKER, warnings=[MARKER], fusion_error=MARKER,
                             references=[dict(id=MARKER, name=MARKER, path=None)],
                             references_unreadable=True, references_out_of_date=True)
                if outcome == 'missing':
                    entry['files'][0]['path'] = MARKER + '.f3d'
                elif outcome == 'changed':
                    entry['files'][0]['sha256'] = MARKER
                elif outcome == 'archive':
                    (root / '0.f3d').write_bytes(b'broken')
                elif outcome == 'step':
                    (root / '0.step').write_bytes(b'ISO-10303-21;')
                elif outcome == 'bundle':
                    entry['f3z_not_built'] = MARKER
                elif outcome == 'bundle_missing':
                    entry['f3z'] = dict(path=MARKER + '.f3z', bytes=1, sha256=MARKER)
                elif outcome == 'library':
                    manifest['tool_libraries'] = [
                        dict(kind='tool_library', name=MARKER, status='done',
                             path=MARKER + '.json', error=MARKER),
                        dict(kind='tool_library', name=MARKER, status='failed', error=MARKER)]
                else:
                    entry['status'] = outcome
                (root / 'manifest.json').write_text(json.dumps(manifest))
                self.command(root, 'check')
                self.command(root, 'status')
                self.command(root, 'status', '--json')
                if outcome in ('missing', 'changed', 'archive', 'step', 'bundle', 'bundle_missing', 'library'):
                    _, named = self.command(root, 'check', '--names')
                    self.assertIn(MARKER, named)

    def test_result_errors_and_damaged_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder) / MARKER, 1)
            report = dict(mode='export', finished='2026-12-16T12:00:00', fusion_version='2.0.21000',
                          counts=dict(exported=1), errors=[MARKER], stopped_code=MARKER,
                          discovery_errors=[MARKER], tool_libraries=dict(warning=MARKER),
                          f3z=dict(error=MARKER))
            (root / 'autorun-result.json').write_text(json.dumps(report))
            (root / 'autorun.log').write_text(MARKER + ' project 1/1 design 1\n')
            self.command(root, 'status')
            self.command(root, 'status', '--json')
            # An interrupted export with a damaged manifest and recovery copy.
            (root / 'export.lock').write_text(json.dumps(dict(pid=99999999, started=0)))
            original = (root / 'manifest.json').read_text()
            (root / 'manifest.json.recovery').write_text(original)
            (root / 'manifest.json').write_text(MARKER)
            self.command(root, 'check')
            self.command(root, 'status')
            (root / 'manifest.json.recovery').write_text(MARKER)
            self.command(root, 'check')
            self.command(root, 'status')
            (root / 'autorun-result.json').write_text(MARKER)
            self.command(root, 'status', '--json')

    def test_fake_fusion_export(self):
        from tests.test_autorun import AutorunTests
        fixture = AutorunTests()
        fixture.setUp()
        try:
            for file in fixture.files:
                file.name = MARKER
            for hub in fixture.data.dataHubs.items:
                hub.name = MARKER
                for project in hub.dataProjects.items:
                    project.name = MARKER
                    project.rootFolder.name = MARKER
                    for folder in project.rootFolder.dataFolders.items:
                        folder.name = MARKER
            fixture.run_with()
            self.command(fixture.output, 'check')
            self.command(fixture.output, 'status')
            self.command(fixture.output, 'status', '--json')
        finally:
            fixture.doCleanups()

    def test_io_errors_do_not_print_exception_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 1)
            with patch.object(autorun.package_checks(), 'check_folder',
                              side_effect=PermissionError(MARKER)):
                code, text = self.command(root, 'check')
                self.assertEqual(code, 1)
                self.assertIn('PermissionError', text)
            with patch.object(autorun, 'summary', side_effect=OSError(MARKER)):
                code, text = self.command(root, 'status')
                self.assertEqual(code, 1)
                self.assertIn('OSError', text)
