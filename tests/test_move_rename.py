"""Combined cloud moves and renames, through the real export and report pipeline."""
import contextlib
import csv
import io
import os
import unittest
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

# Keep the shared test case out of this module's discovery.
del Base
