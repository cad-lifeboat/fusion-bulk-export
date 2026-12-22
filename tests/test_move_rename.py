"""Combined cloud moves and renames, through the real export and report pipeline."""
import contextlib
import csv
import io
import os
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.test_assemblies import ExportTests as Base, launcher
from fusion_bulk_export import checks, report
from fusion_bulk_export.core import Exporter


class MoveRenameTests(unittest.TestCase):
    setUp = Base.setUp
    run_export = Base.run_export
    linked = Base.linked
    entries = Base.entries
    archive_path = Base.archive_path
    def verify_paths(self, exporter):
        self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.check(self.root), 0)
        report.write(exporter)
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        with (self.root / 'index.csv').open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        for entry in exporter.manifest['entries']:
            if entry['status'] == 'done':
                path = self.archive_path(entry)
                self.assertTrue((self.root / path).is_file())
                self.assertIn(path.replace(' ', '%20'), page)
                self.assertIn(path, [row['archive'] for row in rows])

    def test_move_rename_collision_and_link(self):
        part = fake.File('Part', 'part')
        assembly = self.linked('assembly', part)
        resident = fake.File('New', 'resident')
        target = fake.folder('Target', [resident], identity='target')
        data = fake.data([part, assembly], [target])
        exporter, _ = self.run_export(data, f3z_bundles=True)
        old = self.archive_path(self.entries(exporter)['part'])
        resident_path = self.archive_path(self.entries(exporter)['resident'])
        resident_hash = checks.file_sha256(self.root / resident_path)
        project = data.dataHubs.item(0).dataProjects.item(0)
        project.rootFolder.dataFiles.items.remove(part)
        target.dataFiles.items.append(part)
        part.name = 'New'
        exporter, counts = self.run_export(data, f3z_bundles=True)
        entries = self.entries(exporter)
        path = self.archive_path(entries['part'])
        self.assertIn('/Target/New~', path)
        self.assertFalse((self.root / old).exists())
        self.assertEqual(checks.file_sha256(self.root / resident_path), resident_hash)
        self.assertEqual(entries['part']['name'], part.name)
        self.assertEqual(entries['assembly']['references'][0]['path'], path)
        self.assertEqual(counts['renamed'], 1)
        bundle = entries['assembly'].get('f3z')
        if bundle:
            member = next(member for member in bundle['members'] if member['id'] == part.id)
            self.assertEqual(member['sha256'], checks.file_sha256(self.root / path))
            # A moved or renamed member makes the bundle stale, so this run builds it again.
            self.assertEqual(member['path'], path)
            self.assertEqual(exporter.run_info['f3z']['built'], 1)
        else:
            self.assertTrue(entries['assembly'].get('f3z_not_built'))
        self.assertEqual(counts['exported'], 0)
        self.verify_paths(exporter)

    def test_folder_and_project_rename_with_older_versions(self):
        part, other = fake.File('Part', 'part'), fake.File('Other', 'other')
        folder = fake.folder('Before', [part, other], identity='folder')
        data = fake.data(folders=[folder])
        self.run_export(data, older_versions='keep')
        part.versionNumber = part.latestVersionNumber = 4
        self.run_export(data, older_versions='keep')
        folder.name = 'After'
        project = data.dataHubs.item(0).dataProjects.item(0)
        exporter, counts = self.run_export(data, older_versions='keep')
        self.assertEqual(counts['exported'], 0)
        self.assertTrue(all('/Project/After/' in self.archive_path(e)
                            for e in exporter.manifest['entries'] if e['status'] == 'done'
                            and e['version'] == 4))
        project.name = 'Changed'
        exporter, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 0)
        current = [e for e in exporter.manifest['entries'] if e['status'] == 'done']
        self.assertEqual(len(current), 2)
        self.assertTrue(all('/Changed/After/' in self.archive_path(e) for e in current))
        older = [e for e in exporter.manifest['entries'] if e['status'] == 'moved']
        self.assertEqual(len(older), 1)
        self.assertTrue(all((self.root / f['moved_to']).exists() for f in older[0]['moved_files']))
        self.verify_paths(exporter)
        moved_paths = {f['moved_to'] for f in older[0]['moved_files']}
        part.versionNumber = part.latestVersionNumber = 5
        exporter, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 1)
        current = [e for e in exporter.manifest['entries'] if e['status'] == 'done']
        self.assertEqual(len(current), 2)
        self.assertEqual(len({e['id'] for e in current}), 2)
        exporter, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 0)
        moved = [e for e in exporter.manifest['entries'] if e['status'] == 'moved']
        self.assertEqual(len(moved), 2)
        self.assertTrue(moved_paths.issubset(
            {f['moved_to'] for e in moved for f in e['moved_files']}))
        self.verify_paths(exporter)

    def test_interrupted_move_then_rename(self):
        part = fake.File('Part', 'part')
        target = fake.folder('Target', identity='target')
        data = fake.data([part], [target])
        self.run_export(data)
        root = data.dataHubs.item(0).dataProjects.item(0).rootFolder
        root.dataFiles.items.remove(part)
        target.dataFiles.items.append(part)
        real = os.link
        calls = []

        def interrupt(source, destination):
            if calls:
                raise KeyboardInterrupt()
            calls.append(source)
            return real(source, destination)

        with patch('fusion_bulk_export.core.os.link', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_export(data)
        pending = Exporter(self.root, self.adapter)
        self.assertIn('move_plan', self.entries(pending)['part'])
        part.name = 'Next'
        exporter, counts = self.run_export(data)
        entry = self.entries(exporter)['part']
        self.assertNotIn('move_plan', entry)
        self.assertIn('/Target/Next v', self.archive_path(entry))
        self.assertEqual(counts['exported'], 0)
        self.verify_paths(exporter)


class CaseInsensitiveDisk:
    """Makes the os calls core.py uses act like a case-insensitive, normalization-insensitive
    disk (Windows, macOS) on top of the host's real folder."""

    def __init__(self):
        self.real = dict(lexists=os.path.lexists, samefile=os.path.samefile, link=os.link,
                         unlink=os.unlink, rename=os.rename, stat=os.stat,
                         listdir=os.listdir, makedirs=os.makedirs, replace=os.replace)
        self.patches = []

    @staticmethod
    def fold(name):
        return unicodedata.normalize('NFC', name).casefold()

    def canon(self, path):
        """The path with every part spelled the way it is on disk, where one exists."""
        path = Path(os.fspath(path))
        parent, name = path.parent, path.name
        if parent != path:
            parent = self.canon(parent)
            try:
                for other in os.listdir(parent):
                    if self.fold(other) == self.fold(name):
                        return parent / other
            except OSError:
                pass
        return parent / name

    def lexists(self, path):
        return self.real['lexists'](self.canon(path))

    def samefile(self, one, two):
        return self.real['samefile'](self.canon(one), self.canon(two))

    def listdir(self, path='.'):
        return self.real['listdir'](self.canon(path))

    def replace(self, source, target, *args, **kwargs):
        target = Path(os.fspath(target))
        return self.real['replace'](source, self.canon(target.parent) / target.name, *args, **kwargs)

    def makedirs(self, path, *args, **kwargs):
        return self.real['makedirs'](self.canon(path), *args, **kwargs)

    def link(self, source, target, *args, **kwargs):
        if self.lexists(target):
            raise FileExistsError(target)
        return self.real['link'](self.canon(source), self.canon(target), *args, **kwargs)

    def unlink(self, path, *args, **kwargs):
        return self.real['unlink'](self.canon(path), *args, **kwargs)

    def stat(self, path, *args, **kwargs):
        return self.real['stat'](self.canon(path) if isinstance(path, (str, os.PathLike)) else path,
                                 *args, **kwargs)

    def rename(self, source, target, *args, **kwargs):
        source, target = self.canon(source), Path(os.fspath(target))
        target = self.canon(target.parent) / target.name
        if self.fold(source.name) != self.fold(target.name) and self.real['lexists'](target):
            raise FileExistsError(target)
        return self.real['rename'](source, target, *args, **kwargs)

    def __enter__(self):
        for target, name in (('os.path.lexists', 'lexists'), ('os.path.samefile', 'samefile'),
                             ('os.link', 'link'), ('os.unlink', 'unlink'), ('os.rename', 'rename'),
                             ('os.stat', 'stat'), ('os.listdir', 'listdir'),
                             ('os.makedirs', 'makedirs'), ('os.replace', 'replace')):
            patcher = patch('fusion_bulk_export.core.' + target, getattr(self, name))
            patcher.start()
            self.patches.append(patcher)
        return self

    def __exit__(self, *exc):
        for patcher in reversed(self.patches):
            patcher.stop()


class CaseOnlyRenameTests(unittest.TestCase):
    setUp = Base.setUp
    run_export = Base.run_export
    entries = Base.entries
    archive_path = Base.archive_path
    verify_paths = MoveRenameTests.verify_paths

    def disk(self):
        return {p.relative_to(self.root).as_posix(): checks.file_sha256(p)
                for p in self.root.rglob('*') if p.is_file() and p.suffix in ('.f3d', '.step')}

    def rerun(self, data, after, report_links=True):
        before = self.disk()
        with CaseInsensitiveDisk():
            exporter, counts = self.run_export(data)
        self.assertEqual(counts['exported'], 0)
        self.assertEqual(counts['failed'], 0)
        self.assertEqual(sorted(self.disk().values()), sorted(before.values()))
        self.assertEqual(len(self.disk()), len(before))
        for entry in exporter.manifest['entries']:
            if entry['status'] == 'done':
                for part in self.archive_path(entry).split('/'):
                    self.assertNotIn('~', part)
                    self.assertNotIn(' (2)', part)
                self.assertTrue(entry['files'])
        names = {p.rsplit('/', 1)[-1] for p in self.disk()}
        for entry in exporter.manifest['entries']:
            if entry['status'] == 'done':
                self.assertIn(self.archive_path(entry).rsplit('/', 1)[-1], names)
        self.assertNotIn('rename_pending', str(exporter.manifest))
        self.assertNotIn('move_plan', str(exporter.manifest))
        if report_links:
            self.verify_paths(exporter)
        else:
            self.assertEqual(checks.check_folder(self.root)['failed_checks'], 0)
        return exporter, counts

    def test_design_renamed_only_in_case(self):
        part = fake.File('bracket', 'part')
        data = fake.data([part])
        self.run_export(data)
        part.name = 'Bracket'
        exporter, _ = self.rerun(data, 'Bracket')
        self.assertEqual(self.entries(exporter)['part']['name'], 'Bracket')
        self.assertIn('/Bracket v', self.archive_path(self.entries(exporter)['part']))

    def test_folder_renamed_only_in_case(self):
        part = fake.File('Part', 'part')
        folder = fake.folder('bracket', [part], identity='folder')
        data = fake.data(folders=[folder])
        self.run_export(data)
        folder.name = 'Bracket'
        exporter, _ = self.rerun(data, 'Bracket')
        self.assertIn('/Bracket/', self.archive_path(self.entries(exporter)['part']))

    def test_project_renamed_only_in_case(self):
        part = fake.File('Part', 'part')
        data = fake.data([part])
        project = data.dataHubs.item(0).dataProjects.item(0)
        project.name = 'bracket'
        self.run_export(data)
        project.name = 'Bracket'
        exporter, _ = self.rerun(data, 'Bracket')
        self.assertIn('/Bracket/', self.archive_path(self.entries(exporter)['part']))

    def test_renamed_only_in_unicode_form(self):
        part = fake.File('Caf\u00e9', 'part')
        folder = fake.folder('Caf\u00e9', [fake.File('Other', 'other')], identity='folder')
        data = fake.data([part], [folder])
        self.run_export(data)
        part.name = unicodedata.normalize('NFD', part.name)
        folder.name = unicodedata.normalize('NFD', folder.name)
        self.rerun(data, 'NFD', report_links=False)

    def test_case_rename_interrupted_between_steps(self):
        part = fake.File('Part', 'part')
        folder = fake.folder('bracket', [part], identity='folder')
        data = fake.data(folders=[folder])
        self.run_export(data)
        folder.name = 'Bracket'
        part.name = 'Widget'
        calls = []
        real = os.rename

        def interrupt(source, destination):
            if calls:
                raise KeyboardInterrupt()
            calls.append(source)
            return real(source, destination)

        before = self.disk()
        with CaseInsensitiveDisk() as disk:
            disk.real['rename'] = interrupt
            with self.assertRaises(KeyboardInterrupt):
                self.run_export(data)
        self.assertEqual(sorted(self.disk().values()), sorted(before.values()))
        part.name = 'WIDGET'
        self.rerun(data, 'resumed')


# Keep the shared test case out of this module's discovery.
del Base
