"""Remembered dialog settings: where they live, reading and merging, folder facts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_app_data_folder_per_system_never_beside_the_add_in(self):
        mac = settings.settings_path('darwin', {}, home='/Users/u')
        self.assertEqual(mac.as_posix(), '/Users/u/Library/Application Support/FusionBulkExport/settings.json')
        win = settings.settings_path('win32', {'APPDATA': '/appdata'}, home='/h')
        self.assertEqual(win.as_posix(), '/appdata/FusionBulkExport/settings.json')
        self.assertEqual(settings.settings_path('darwin', {'FUSION_BULK_EXPORT_SETTINGS': '/t/s.json'}).as_posix(),
                         '/t/s.json')
        add_in = Path(settings.__file__).resolve().parents[1]
        self.assertNotIn(str(add_in), str(settings.settings_path('darwin', {})))

    def test_load_and_store_merge(self):
        path = self.root / 'deep' / 'settings.json'
        self.assertEqual(settings.load(path), {})
        self.assertTrue(settings.store(dict(output='/a'), path))
        self.assertTrue(settings.store(dict(mode='Everything'), path))
        self.assertEqual(settings.load(path), dict(output='/a', mode='Everything'))
        path.write_text('[1, 2')
        self.assertEqual(settings.load(path), {})

    def test_store_failure_is_quiet(self):
        blocker = self.root / 'file'
        blocker.write_text('')
        self.assertFalse(settings.store(dict(output='/a'), blocker / 'settings.json'))

    def test_invalid_remembered_output_is_ignored(self):
        path = self.root / 'settings.json'
        for output in (42, True, ['folder'], {'path': 'folder'}, 'bad\0path'):
            with self.subTest(output=output):
                path.write_text(json.dumps(dict(output=output, step=False)), encoding='utf-8')
                self.assertEqual(settings.load(path), dict(step=False))

    def test_unencodable_setting_does_not_escape_store(self):
        path = self.root / 'settings.json'
        self.assertTrue(settings.store(dict(step=False), path))
        self.assertFalse(settings.store(dict(output='bad\ud800path'), path))
        self.assertEqual(settings.load(path), dict(step=False))

    def test_choices_and_disconnected_unicode_folder_round_trip(self):
        path = self.root / 'settings.json'
        for older in ('move', 'keep', 'delete'):
            for enabled in (True, False):
                choices = dict(output=str(self.root / 'disconnected' / '模型'),
                               step=enabled, older_versions=older, f3z_bundles=enabled,
                               tool_libraries=enabled, other_files=enabled)
                self.assertTrue(settings.store(choices, path))
                self.assertEqual(settings.load(path), choices)
                self.assertEqual(settings.folder_facts(choices['output'])['state'], 'new')

    def test_unreadable_or_invalid_settings_are_quiet(self):
        path = self.root / 'settings.json'
        for content in (b'', b'{broken', b'[]', b'null', b'\xff'):
            path.write_bytes(content)
            self.assertEqual(settings.load(path), {})
        with patch.object(Path, 'read_text', side_effect=PermissionError):
            self.assertEqual(settings.load(path), {})
        with patch.object(Path, 'mkdir', side_effect=OSError(30, 'Read-only filesystem')):
            self.assertFalse(settings.store(dict(step=True), path))

    def test_folder_facts(self):
        self.assertEqual(settings.folder_facts(str(self.root / 'none'))['state'], 'new')
        self.assertEqual(settings.folder_facts(str(self.root))['state'], 'empty')
        (self.root / 'manifest.json').write_text('{oops')
        facts = settings.folder_facts(str(self.root))
        self.assertEqual(facts['state'], 'unreadable')
        self.assertIn('cannot be read', settings.folder_note(facts))
        (self.root / 'manifest.json').write_text(json.dumps(dict(entries=[
            dict(key=json.dumps(['h', 'p1', 'f', 1]), status='done'),
            dict(key='not json', status='done')])))
        facts = settings.folder_facts(str(self.root))
        self.assertEqual((facts['state'], facts['done'], facts['projects']), ('continues', 2, {'p1': 1}))

    def test_default_output(self):
        self.assertEqual(Path(settings.default_output('/home/u')).as_posix(), '/home/u/Documents/FusionExport')


if __name__ == '__main__':
    unittest.main()
