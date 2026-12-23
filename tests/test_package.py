"""Release zip: versioned top folder with README.txt, the two installers and the add-in; nothing that
writes to the user's Fusion account."""
import hashlib
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys
import os
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('package', ROOT / 'scripts' / 'package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)

ENTRY_FILE = 'FusionBulkExport/FusionBulkExport.py'
# Calls that would upload, create, save or delete data in the user's Fusion account.
FORBIDDEN = [
    ('uploadFile', re.compile(r'uploadFile')),
    ('dataProjects.add', re.compile(r'dataProjects\s*\.\s*add\b')),
    ('dataFolders.add', re.compile(r'dataFolders\s*\.\s*add\b')),
    ('saveAs(', re.compile(r'\.saveAs\s*\(')),
    # Document.save(description) always takes an argument; the manifest's own save() takes none.
    ('.save(...)', re.compile(r'\.save\s*\(\s*[^)\s]')),
    ('deleteMe', re.compile(r'deleteMe')),
    # CAM tool libraries are only read (toollibs.py): nothing that imports, updates, renames or
    # deletes a library, a library folder or a library asset.
    ('tool library write', re.compile(r'\.(importToolLibrary|updateToolLibrary|deleteToolLibrary|createFolder|'
                                      r'deleteFolder|deleteAsset|renameAsset|renameFolder)\s*\(')),
]
# The only deleteMe allowed: removing the add-in's own toolbar button, command, and window.
UI_DELETE = re.compile(r'^\s*(_?(control|definition)|resume_window)\.deleteMe\(\)\s*$')


def forbidden_calls(name, text):
    """[(line number, what)] for every forbidden call in one file of the zip."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for what, pattern in FORBIDDEN:
            if not pattern.search(line):
                continue
            if what == 'deleteMe' and name.endswith('/' + ENTRY_FILE) and UI_DELETE.match(line):
                continue
            found.append((number, what))
    return found


def build():
    temp = tempfile.TemporaryDirectory()
    target = package.build(Path(temp.name))
    archive = zipfile.ZipFile(str(target))
    archive.temp = temp
    return target, archive


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.target, cls.archive = build()
        cls.version = package.version()
        cls.top = 'FusionBulkExport-%s/' % cls.version

    @classmethod
    def tearDownClass(cls):
        cls.archive.close()
        cls.archive.temp.cleanup()

    def test_dirty_source_does_not_ship_local_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'repo'
            shutil.copytree(ROOT / 'FusionBulkExport', root / 'FusionBulkExport')
            shutil.copytree(ROOT / 'packaging', root / 'packaging')
            shutil.copy(ROOT / 'LICENSE', root / 'LICENSE')
            dirty = ('tests/test_local.py', 'scratch/private.py', 'local-settings.json',
                     'session.log', '.DS_Store', 'install-stamp.json',
                     'fusion_bulk_export/__pycache__/core.pyc',
                     'fusion_bulk_export/.#core.py', 'fusion_bulk_export/.core.py',
                     'fusion_bulk_export/core.py~', 'fusion_bulk_export/core.py.swp')
            for name in dirty:
                path = root / 'FusionBulkExport' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('private', encoding='utf-8')
            with zipfile.ZipFile(package.build(root / 'dist', root)) as archive:
                for name in dirty:
                    if name != 'install-stamp.json':
                        self.assertNotIn(self.top + 'FusionBulkExport/' + name, archive.namelist())
                stamp = archive.read(self.top + 'FusionBulkExport/install-stamp.json')
                self.assertNotIn(b'private', stamp)

    def test_extracted_zip_imports_all_modules(self):
        with tempfile.TemporaryDirectory() as temp:
            self.archive.extractall(temp)
            source = Path(temp) / self.top / 'FusionBulkExport'
            code = """
import sys, importlib, pathlib
source = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, sys.argv[2])
from tests import fake_adsk
fake_adsk.install()
import adsk.core
# Match the entry-point tests: these two event bases are not in fake_adsk.install().
adsk.core.CommandEventHandler = adsk.core.CommandCreatedEventHandler = object
# tests.__init__ adds the checkout; remove it so missing zip modules cannot fall back to it.
sys.path[:] = [p for p in sys.path if p not in
               (sys.argv[2], str(pathlib.Path(sys.argv[2]) / 'FusionBulkExport'))]
sys.path.insert(0, str(source))
entry = importlib.import_module('FusionBulkExport')
assert pathlib.Path(entry.__file__).resolve() == source / 'FusionBulkExport.py'
for path in (source / 'fusion_bulk_export').glob('*.py'):
    module = importlib.import_module('fusion_bulk_export.' + path.stem)
    assert pathlib.Path(module.__file__).resolve() == path.resolve()
# Also check transitively imported package modules came from the extracted copy.
for name, module in list(sys.modules.items()):
    if name == 'fusion_bulk_export' or name.startswith('fusion_bulk_export.'):
        assert source in pathlib.Path(module.__file__).resolve().parents
"""
            result = subprocess.run([sys.executable, '-B', '-I', '-c', code, str(source),
                                     str(ROOT)],
                                    cwd=temp, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(sys.platform == 'win32', 'needs bash')
    def test_mac_installer_preserves_unrelated_staging_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            self.archive.extractall(base / 'download café space')
            script = base / 'download café space' / self.top / 'Install (macOS).command'
            home = base / 'home'
            addins = home / 'Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns'
            sentinel = addins / '.FusionBulkExport-installing' / 'keep.txt'
            sentinel.parent.mkdir(parents=True)
            sentinel.write_text('keep', encoding='utf-8')
            download = script.parent
            paths = list(download.rglob('*')) + [download]
            for path in paths:
                path.chmod(0o555 if path.is_dir() else 0o444)
            try:
                result = subprocess.run(['bash', str(script)], input='', capture_output=True,
                                        text=True, env=dict(os.environ, HOME=str(home)))
            finally:
                for path in paths:
                    path.chmod(0o755 if path.is_dir() else 0o644)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(sentinel.exists())

    def test_zip_is_byte_identical_in_separate_output_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            first = package.build(Path(temp) / 'first').read_bytes()
            second = package.build(Path(temp) / 'second').read_bytes()
            self.assertEqual(hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest())
            for info in self.archive.infolist():
                self.assertEqual(info.date_time, package.DATE)
            names = self.archive.namelist()
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(names, sorted(names))

    def test_zip_name_and_top_folder(self):
        self.assertEqual(self.target.name, 'FusionBulkExport-%s.zip' % self.version)
        names = self.archive.namelist()
        self.assertTrue(all(name.startswith(self.top) for name in names), names)

    def test_zip_holds_readme_installers_and_add_in(self):
        names = self.archive.namelist()
        for required in ('README.txt', 'Install (macOS).command', 'Install (Windows).bat'):
            self.assertIn(self.top + required, names)
        for required in ('FusionBulkExport.py', 'FusionBulkExport.manifest', 'LICENSE', 'resources/32x32.png',
                         'fusion_bulk_export/core.py', 'fusion_bulk_export/autorun.py', 'ui/tree.js',
                         'ui/tree.html', 'ui/summary.html', 'ui/summary.js', 'fusion_bulk_export/results.py'):
            self.assertIn(self.top + 'FusionBulkExport/' + required, names)
        top_level = {name[len(self.top):].split('/')[0] for name in names}
        self.assertEqual(top_level, {'README.txt', 'Install (macOS).command', 'Install (Windows).bat',
                                     'FusionBulkExport'})

    def test_no_run_time_files_or_caches(self):
        for name in self.archive.namelist():
            self.assertNotIn('__pycache__', name)
            self.assertFalse(name.endswith(('.pyc', '.pyo', '.DS_Store', 'errors.log')), name)
            self.assertNotIn('autorun.json', name)
            self.assertNotIn('autorun-output', name)

    def test_mac_installer_is_executable_with_unix_line_endings(self):
        info = self.archive.getinfo(self.top + 'Install (macOS).command')
        self.assertEqual((info.external_attr >> 16) & 0o777, 0o755)
        data = self.archive.read(info)
        self.assertTrue(data.startswith(b'#!/bin/bash\n'))
        self.assertNotIn(b'\r', data)

    def test_windows_installer_has_crlf_line_endings(self):
        data = self.archive.read(self.top + 'Install (Windows).bat')
        self.assertIn(b'\r\n', data)
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))
        self.assertIn(b'robocopy', data)
        # Every file of the zip carries the same date, so robocopy would skip a file whose size did
        # not change (a manifest going from 0.2.3 to 0.3.1): it must copy those too.
        line = [l for l in data.split(b'\r\n') if b'& robocopy ' in l][0]
        self.assertIn(b' /IS ', line)
        self.assertIn(b' /IT ', line)
        self.assertTrue(data.rstrip().endswith(b'exit /b %RESULT%'))

    def test_other_files_are_not_executable(self):
        for info in self.archive.infolist():
            if not info.filename.endswith('.command'):
                self.assertEqual((info.external_attr >> 16) & 0o777, 0o644, info.filename)

    def test_readme_names_the_version_steps_and_help(self):
        text = self.archive.read(self.top + 'README.txt').decode('utf-8')
        self.assertIn('Fusion Bulk Export %s' % self.version, text)
        self.assertNotIn('{version}', text)
        for needed in ('1. Install', '2. Switch it on in Fusion', '3. Export', 'Big account',
                       'https://github.com/cad-lifeboat/fusion-bulk-export', 'Not affiliated with Autodesk',
                       'click the "+" at the top of the list'):
            self.assertIn(needed, text)
        self.assertEqual(text.count('\n'), text.count('\r\n'))

    def text_files(self):
        for info in self.archive.infolist():
            if info.filename.endswith(('.py', '.js', '.html', '.command', '.bat', '.manifest', '.txt', '.json')):
                yield info.filename, self.archive.read(info).decode('utf-8', 'replace')

    def violations(self):
        return {name: found for name, text in self.text_files() for found in [forbidden_calls(name, text)]
                if found}

    def test_nothing_in_the_zip_can_change_the_fusion_account(self):
        self.assertEqual(self.violations(), {})

    def test_links_are_removed_in_one_guarded_place_only(self):
        # Occurrence.breakLink changes the open document in memory (never the account): called
        # only from fusion.break_links, which only FusionAdapter.linked_copy calls.
        calls = [name for name, text in self.text_files() if re.search(r'\.breakLink\s*\(', text)]
        self.assertEqual(calls, [self.top + 'FusionBulkExport/fusion_bulk_export/fusion.py'])


class ForbiddenCallTests(unittest.TestCase):
    def test_catches_each_forbidden_call(self):
        name = 'FusionBulkExport-1.0.0/FusionBulkExport/fusion_bulk_export/core.py'
        for line, what in [('folder.uploadFile(path)', 'uploadFile'),
                           ('hub.dataProjects.add("x")', 'dataProjects.add'),
                           ('project.rootFolder.dataFolders.add("x")', 'dataFolders.add'),
                           ('document.saveAs("n", folder, "", "")', 'saveAs('),
                           ('document.save("description")', '.save(...)'),
                           ('data_file.deleteMe()', 'deleteMe'),
                           ('_control.deleteMe()', 'deleteMe')]:
            self.assertEqual(forbidden_calls(name, line), [(1, what)], line)

    def test_allows_manifest_save_and_ui_cleanup_in_the_entry_file(self):
        self.assertEqual(forbidden_calls('x/FusionBulkExport/fusion_bulk_export/core.py', '        self.save()'), [])
        entry = 'FusionBulkExport-1.0.0/' + ENTRY_FILE
        self.assertEqual(forbidden_calls(entry, '            _control.deleteMe()\n    _definition.deleteMe()'), [])
        self.assertEqual(forbidden_calls(entry, 'design.deleteMe()'), [(1, 'deleteMe')])


if __name__ == '__main__':
    unittest.main()


class ManifestIdTests(unittest.TestCase):
    # Add-in stores and installers identify the add-in by this id: it must never change once published
    # (0.4.2 onward). Fusion itself keeps Run on Startup by name and path, so the id does not affect it.
    STABLE_ID = '07e296c8-3640-4485-9e8b-19407bbf8eb6'

    def test_manifest_keeps_its_published_id(self):
        import json
        manifest = json.loads((ROOT / 'FusionBulkExport' / 'FusionBulkExport.manifest').read_text(encoding='utf-8'))
        self.assertEqual(manifest.get('id'), self.STABLE_ID)
