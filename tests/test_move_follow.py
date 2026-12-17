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
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)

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

    def test_cross_project_journal_replaces_old_key(self):
        old = dict(key='old', kind='design', id='id', version=1)
        new = dict(old, key='new')
        manifest = dict(entries=[old])
        journal.replay(manifest, [old, new])
        self.assertEqual(manifest['entries'], [new])
