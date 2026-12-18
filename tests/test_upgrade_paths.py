"""Upgrade selection and activation without Fusion or a real account."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_install import install, load, tree

autorun = load('autorun')


class UpgradePathsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / install.MANIFEST).write_text('{"version":"0.7.3"}')
        (self.source / 'FusionBulkExport.py').write_text('# current\n')
        self.installed = self.root / 'AddIns' / install.NAME

    def seed(self, version):
        self.installed.mkdir(parents=True)
        (self.installed / install.MANIFEST).write_text(json.dumps({'version': version}))
        (self.installed / 'FusionBulkExport.py').write_text('# old\n')

    def update(self, copied, message):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(autorun.update_addin(self.installed, self.source), copied)
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn(message, lines[0])

    def snapshot(self):
        return {name: (self.installed / name).read_bytes() for name in tree(self.installed)}

    def test_legacy_layouts_upgrade_as_a_whole_and_keep_job_state(self):
        for version in ('0.4.5', '0.6.2', '0.7.2'):
            with self.subTest(version=version):
                self.installed = self.root / version / install.NAME
                self.seed(version)
                (self.installed / 'obsolete.py').write_text('# obsolete')
                (self.installed / 'autorun.json').write_text('{"mode":"inventory"}')
                self.update(True, 'Updating')
                self.assertEqual(install.content_hash(self.installed), install.content_hash(self.source))
                self.assertFalse((self.installed / 'obsolete.py').exists())
                self.assertEqual((self.installed / 'autorun.json').read_text(), '{"mode":"inventory"}')

    def test_newer_version_is_kept_even_with_matching_code(self):
        self.seed('0.8.0')
        for matching in (False, True):
            if matching:
                (self.installed / 'FusionBulkExport.py').write_bytes((self.source / 'FusionBulkExport.py').read_bytes())
            before = self.snapshot()
            self.update(False, 'never downgraded')
            self.assertEqual(self.snapshot(), before)

    def test_missing_manifest_repairs_working_copy(self):
        self.seed('0.7.2')
        (self.installed / install.MANIFEST).rename(self.root / 'saved-manifest')
        self.update(True, 'manifest is missing or unreadable')
        self.assertEqual(install.content_hash(self.installed), install.content_hash(self.source))

    def test_symlinked_addins_folder(self):
        actual = self.root / 'actual'
        actual.mkdir()
        try:
            self.installed.parent.symlink_to(actual, target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.seed('0.7.2')
        self.update(True, 'Updating')
        self.assertTrue(self.installed.parent.is_symlink())
        self.assertEqual(install.content_hash(actual / install.NAME), install.content_hash(self.source))

    def test_read_only_old_copy_survives_denied_rename(self):
        self.seed('0.7.2')
        before = self.snapshot()
        rename = Path.rename
        def denied(path, destination):
            if path == self.installed:
                raise PermissionError('read only')
            return rename(path, destination)
        with contextlib.redirect_stdout(io.StringIO()) as output, patch.object(Path, 'rename', denied):
            with self.assertRaisesRegex(SystemExit, 'writable') as error:
                autorun.update_addin(self.installed, self.source)
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(len(str(error.exception).splitlines()), 1)
        self.assertEqual(self.snapshot(), before)

    def test_busy_job_keeps_working_copy(self):
        self.seed('0.7.2')
        (self.installed / 'autorun.alive').write_text('{"busy":"job"}')
        before = self.snapshot()
        self.update(False, 'export is running')
        self.assertEqual(self.snapshot(), before)
