"""Run the shipped double-click installer on its native OS, without Fusion."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('installer_package', ROOT / 'scripts/package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


@unittest.skipUnless(sys.platform in ('win32', 'darwin'), 'requires the native installer OS')
class DoubleClickInstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        archive_path = package.build(cls.root / 'release')
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(cls.root / 'download space 日本語')
        cls.download = next((cls.root / 'download space 日本語').iterdir())
        cls.expected = cls.snapshot(cls.download / 'FusionBulkExport')

    def setUp(self):
        self.case = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(self.case.cleanup)
        self.home = Path(self.case.name) / 'user space 日本語'
        self.home.mkdir()
        relative = ('Autodesk/Autodesk Fusion 360/API/AddIns' if sys.platform == 'win32'
                    else 'Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns')
        self.addins = self.home / relative
        self.addins.mkdir(parents=True)
        self.installed = self.addins / 'FusionBulkExport'
        self.backup = self.addins / '.FusionBulkExport-backup'

    @staticmethod
    def snapshot(folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes()
                for p in folder.rglob('*') if p.is_file()}

    def seed(self, folder):
        folder.mkdir()
        (folder / 'FusionBulkExport.manifest').write_text('{"version":"0.0.1"}', encoding='utf-8')
        (folder / 'obsolete.txt').write_bytes(b'old extra file')
        return self.snapshot(folder)

    def run_installer(self, success):
        env = dict(os.environ, HOME=str(self.home), APPDATA=str(self.home))
        if sys.platform == 'win32':
            # cmd's outer quotes preserve the batch filename's spaces and parentheses.
            command = '"%s" /d /s /c ""%s""' % (
                os.environ.get('COMSPEC', 'cmd.exe'),
                self.download / package.WINDOWS_INSTALLER)
        else:
            command = ['/bin/bash', str(self.download / package.MAC_INSTALLER)]
        # A newline satisfies both pause and read; EOF also prevents an interactive wait.
        result = subprocess.run(command, input=b'\n', stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env, timeout=20)
        if success:
            self.assertEqual(result.returncode, 0)
            self.assertEqual(self.snapshot(self.installed), self.expected)
            self.assertEqual({p.name for p in self.addins.iterdir()}, {'FusionBulkExport'})
        else:
            self.assertEqual(result.returncode, 1)

    def test_clean_install_in_unicode_path(self):
        self.run_installer(True)

    def test_replaces_older_addin_and_removes_extra_file(self):
        self.seed(self.installed)
        self.run_installer(True)

    def test_busy_leaves_old_addin_untouched(self):
        self.seed(self.installed)
        (self.installed / 'autorun.alive').write_text(json.dumps({'busy': 'export'}), encoding='utf-8')
        before = self.snapshot(self.installed)
        self.run_installer(False)
        self.assertEqual(self.snapshot(self.installed), before)
        self.assertEqual({p.name for p in self.addins.iterdir()}, {'FusionBulkExport'})

    def test_interrupted_backup_is_replaced(self):
        self.seed(self.backup)
        self.run_installer(True)

    def test_interrupted_busy_backup_is_restored_before_refusal(self):
        self.seed(self.backup)
        (self.backup / 'autorun.alive').write_text(json.dumps({'busy': 'export'}), encoding='utf-8')
        before = self.snapshot(self.backup)
        self.run_installer(False)
        self.assertEqual(self.snapshot(self.installed), before)
        self.assertFalse(self.backup.exists())

    def test_unwritable_addins_leaves_old_addin_untouched(self):
        before = self.seed(self.installed)
        if sys.platform == 'win32':
            sid = subprocess.check_output(
                ['powershell', '-NoProfile', '-Command',
                 '[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value'],
                text=True, timeout=10).strip()
            subprocess.run(['icacls', str(self.addins), '/deny', '*' + sid + ':(WD,AD,DC)'],
                           check=True, stdout=subprocess.PIPE, timeout=10)
            self.addCleanup(subprocess.run,
                            ['icacls', str(self.addins), '/remove:d', '*' + sid],
                            check=True, stdout=subprocess.PIPE, timeout=10)
        else:
            self.addins.chmod(0o555)
            self.addCleanup(self.addins.chmod, 0o755)
        # Verify the permission setup really denies creation on this runner.
        with self.assertRaises(PermissionError):
            (self.addins / 'write-probe').mkdir()
        self.run_installer(False)
        self.assertEqual(self.snapshot(self.installed), before)
        self.assertEqual({p.name for p in self.addins.iterdir()}, {'FusionBulkExport'})


if __name__ == '__main__':
    unittest.main()
