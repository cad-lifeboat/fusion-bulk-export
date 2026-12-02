"""Inventory traversal regressions, using synthetic account data only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export.autorun import inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.log = NS(write=lambda line: self.lines.append(line))
        self.lines = []

    def test_deep_folders_keep_paths_and_ids(self):
        folder = fake.folder(files=[fake.File()])
        depth = sys.getrecursionlimit() + 20
        for n in range(depth):
            folder = fake.folder('Folder', folders=[folder], identity=str(n))
        data = fake.data()
        data.dataHubs.item(0).dataProjects.item(0).rootFolder = folder
        result = inventory(data, self.log)
        entry = result['hubs']['hub-1']['projects']['project-1']['files'][0]
        self.assertEqual(len(entry['path']), depth)
        self.assertEqual(len(entry['folder_ids']), depth)
        self.assertEqual(result['counts']['unreadable'], 0)

    def test_cancel_within_large_project(self):
        data = fake.data([fake.File(identity=str(n)) for n in range(3000)])
        events = []
        with patch('adsk.doEvents', side_effect=lambda: events.append(True)):
            result = inventory(data, self.log, stop=lambda: len(events) >= 3)
        self.assertTrue(result['stopped'])
        self.assertLess(result['counts']['files'], 3000)
        self.assertIn('inventory stopped', self.lines)

    def test_cancel_in_empty_folder_tree(self):
        data = fake.data(folders=[fake.folder('Folder') for _ in range(30)])
        events = []
        with patch('adsk.doEvents', side_effect=lambda: events.append(True)):
            result = inventory(data, self.log, stop=lambda: len(events) >= 3)
        self.assertTrue(result['stopped'])
        self.assertEqual(result['counts']['files'], 0)

    def test_unreadable_and_empty_hubs_have_counts_only_logs(self):
        data = fake.data()
        hub = data.dataHubs.item(0)
        hub.dataProjects.item(0).rootFolder.dataFiles = None
        data.dataHubs.items.extend([NS(id='empty', name='Private empty', dataProjects=fake.Collection()),
                                    NS(id='lost', name='Private lost', dataProjects=None)])
        result = inventory(data, self.log)
        self.assertEqual(result['counts']['hubs'], 3)
        self.assertEqual(result['counts']['unreadable'], 2)
        self.assertNotIn('Private', '\n'.join(self.lines))

    def test_checkpoints_are_readable_and_do_not_touch_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            manifest = output / 'manifest.json'
            manifest.write_bytes(b'preserved export')
            result = inventory(fake.data([fake.File()]), self.log, output=output)
            self.assertEqual(json.loads((output / 'inventory.json').read_text())['counts'], result['counts'])
            self.assertEqual(manifest.read_bytes(), b'preserved export')

    def test_interrupted_checkpoint_keeps_previous_json_readable(self):
        from fusion_bulk_export import core
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            target = output / 'inventory.json'
            previous = {'counts': {'files': 7}}
            core.atomic_write(target, previous)

            def interrupt(temporary, destination):
                self.assertEqual(json.loads(target.read_text()), previous)
                # The replacement is already complete JSON before publication.
                self.assertEqual(json.loads(Path(temporary).read_text())['counts']['files'], 1)
                raise KeyboardInterrupt()

            with patch.object(core, 'replace_manifest', side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    inventory(fake.data([fake.File()]), self.log, output=output)
            self.assertEqual(json.loads(target.read_text()), previous)

    def test_inventory_and_export_reuse_the_same_output(self):
        from tests import test_autorun
        fixture = test_autorun.AutorunTests('test_inventory_opens_nothing')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.run_with(mode='inventory')
        first = fixture.run_with()
        self.assertEqual(first['counts']['exported'], 3)
        manifest = (fixture.output / 'manifest.json').read_bytes()
        listing = fixture.run_with(mode='inventory')
        self.assertEqual(listing['counts']['files'], 4)
        self.assertEqual((fixture.output / 'manifest.json').read_bytes(), manifest)
        second = fixture.run_with()
        self.assertEqual(second['counts']['exported'], 0)
        self.assertEqual(second['counts']['up_to_date'], 3)
        self.assertEqual(second['counts']['files_up_to_date'], 1)
