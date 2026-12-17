"""Unchanged designs follow cloud locations without opening Fusion documents."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS
from tests import fake_adsk as fake
from fusion_bulk_export.core import Exporter
from fusion_bulk_export import journal
fake.install()
from fusion_bulk_export.fusion import FusionAdapter


class MoveTests(unittest.TestCase):
    def test_moves_and_retries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            file = fake.File('Part', 'part')
            adapter = FusionAdapter(NS(documents=fake.Documents()))

            def run(folder, project='project-1'):
                data = fake.data(folders=[fake.folder(folder, files=[file])])
                data.dataHubs.item(0).dataProjects.item(0).id = project
                exporter = Exporter(root, adapter)
                counts = exporter.run(data)
                entry = json.loads((root / 'manifest.json').read_text())['entries'][0]
                return counts, entry

            _, original = run('A')
            with patch.object(adapter, 'export', side_effect=AssertionError('opened')):
                counts, sibling = run('B')
                self.assertEqual(counts['moved'], 1)
                self.assertNotEqual(original['files'][0]['path'], sibling['files'][0]['path'])
                manifest = json.loads((root / 'manifest.json').read_text())
                manifest['entries'][0]['references'] = [dict(id='part', version=3, path=sibling['files'][0]['path'])]
                (root / 'manifest.json').write_text(json.dumps(manifest))
                real_link, real_unlink = os.link, os.unlink

                collisions = []

                def clash_link(source, target, *args, **kwargs):
                    if str(source).endswith('.f3d'):
                        Path(target).write_bytes(b'occupied')
                        collisions.append(Path(target))
                    return real_link(source, target, *args, **kwargs)

                def locked_unlink(source, *args, **kwargs):
                    if str(source).endswith('.f3d'):
                        raise PermissionError()
                    return real_unlink(source, *args, **kwargs)

                with patch('fusion_bulk_export.core.os.link', side_effect=clash_link):
                    counts, clash = run('C', 'project-2')
                self.assertEqual(counts['failed'], 1)
                self.assertEqual(clash['relocate_error'], 'FileExistsError')
                self.assertEqual(collisions[0].read_bytes(), b'occupied')
                # Move the foreign file aside; the pending plan can now be retried.
                collisions[0].rename(root / 'foreign-file')
                with patch('fusion_bulk_export.core.os.unlink', side_effect=locked_unlink):
                    counts, failed = run('C', 'project-2')
                self.assertEqual(counts['failed'], 1)
                self.assertEqual(failed['relocate_error'], 'PermissionError')
                counts, final = run('C', 'project-2')
                self.assertEqual(counts['moved'], 1)
                self.assertNotIn('move_plan', final)
                self.assertEqual(final['references'][0]['path'], final['files'][0]['path'])
                self.assertFalse((root / sibling['files'][0]['path']).exists())
                self.assertTrue(all((root / info['path']).exists() for info in final['files']))

            file.versionNumber += 1
            counts, _ = run('D', 'project-2')
            self.assertEqual(counts['exported'], 1)
            self.assertEqual(counts.get('moved', 0), 0)

    def move_then_version(self, policy):
        """Export v1, move and rename the design, publish v2, export again."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        file = fake.File('Part', 'part', version=1)
        adapter = FusionAdapter(NS(documents=fake.Documents()))

        def run(folder):
            data = fake.data(folders=[fake.folder(folder, files=[file])])
            exporter = Exporter(root, adapter)
            counts = exporter.run(data, older_versions=policy)
            return exporter, counts

        run('A')
        first = [e for e in json.loads((root / 'manifest.json').read_text())['entries']]
        v1_paths = [i['path'] for i in first[0]['files']]
        file.name = 'Renamed part'
        file.versionNumber = file.latestVersionNumber = 2
        exporter, counts = run('B')
        manifest = json.loads((root / 'manifest.json').read_text())
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(counts.get('failed', 0), 0)
        done = [e for e in manifest['entries'] if e['version'] == 2]
        old = [e for e in manifest['entries'] if e['version'] == 1]
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]['status'], 'done')
        newest = done[0]
        self.assertEqual(newest['version'], 2)
        self.assertEqual(newest['path'], ['B'])
        for info in newest['files']:
            self.assertTrue((root / info['path']).exists())
            self.assertIn('Renamed part', info['path'])
            self.assertIn('/B/', '/' + info['path'])
        for path in v1_paths:
            self.assertFalse((root / path).exists() and policy == 'move', path)
        return root, exporter, manifest, newest, old, v1_paths

    def assert_check_clean(self, root):
        from fusion_bulk_export import checks
        self.assertEqual(checks.check_folder(root)['failed_checks'], 0)

    def test_move_rename_then_new_version_moves_older_files(self):
        root, exporter, manifest, _, old, v1_paths = self.move_then_version('move')
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0]['status'], 'moved')
        self.assertEqual(old[0]['version'], 1)
        for item in old[0]['moved_files']:
            self.assertTrue(item['moved_to'].startswith('Older versions/'))
            self.assertTrue((root / item['moved_to']).exists())
            self.assertFalse((root / item['path']).exists())
        self.assertTrue(set(v1_paths) <= {i['path'] for i in old[0]['moved_files']})
        self.assertIn('Hub/Project/A/', old[0]['moved_files'][0]['path'])
        # No manifest path points at a file that is gone, apart from moved entries' sources.
        live = [i['path'] for e in manifest['entries'] if e['status'] == 'done' for i in e['files']]
        self.assertTrue(all((root / path).exists() for path in live))
        self.assertFalse(set(live) & set(v1_paths))
        self.assertEqual(exporter.run_info['counts']['exported'], 1)
        self.assertEqual(exporter.run_info['moved'], dict(versions=1, files=3, kept=0, errors=0))
        self.assert_check_clean(root)

    def test_move_rename_then_new_version_keep_leaves_older_where_exported(self):
        root, exporter, _, _, old, v1_paths = self.move_then_version('keep')
        # "keep" leaves the older version's files where they were written: the old folder.
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0]['status'], 'done')
        self.assertEqual([i['path'] for i in old[0]['files']], v1_paths)
        for path in v1_paths:
            self.assertTrue((root / path).exists())
            self.assertIn('/A/', '/' + path)
            self.assertNotIn('Older versions', path)
        self.assertFalse((root / 'Older versions').exists())
        self.assertFalse(exporter.run_info.get('moved'))
        self.assert_check_clean(root)

    def test_cross_project_journal_replaces_old_key(self):
        old = dict(key='old', kind='design', id='id', version=1)
        new = dict(old, key='new')
        manifest = dict(entries=[old])
        journal.replay(manifest, [old, new])
        self.assertEqual(manifest['entries'], [new])
