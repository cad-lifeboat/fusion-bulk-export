"""Real Fusion sometimes fails to read a listing once: no folder may be left out for that."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.test_assemblies import ExportTests as Base
from fusion_bulk_export import core
from fusion_bulk_export.autorun import find_folder, inventory

HICCUP = '2 : InternalValidationError : dataFile'


class Flaky(fake.Collection):
    """Raises error the first times its last item is read."""
    def __init__(self, items, times, error=HICCUP):
        super().__init__(*items)
        self.times, self.error, self.reads = times, error, 0

    def item(self, index):
        if index == len(self.items) - 1:
            self.reads += 1
            if self.reads <= self.times:
                raise RuntimeError(self.error)
        return super().item(index)


class ListingRetryTests(unittest.TestCase):
    run_export = Base.run_export
    entries = Base.entries

    def setUp(self):
        Base.setUp(self)
        self.pauses = []
        pause = patch.object(core.time, 'sleep', self.pauses.append)
        pause.start()
        self.addCleanup(pause.stop)

    def account(self, times, error=HICCUP):
        inner = fake.folder('Inner', [fake.File('C', 'c')], identity='inner')
        top = fake.folder('Top', identity='top')
        top.dataFiles = Flaky([fake.File('A', 'a'), fake.File('B', 'b')], times, error)
        top.dataFolders = Flaky([inner], times, error)
        return fake.data(folders=[top]), top

    def test_every_design_is_exported_once_after_a_hiccup(self):
        data, _ = self.account(times=2)
        exporter, counts = self.run_export(data)
        self.assertEqual(set(self.entries(exporter)), {'a', 'b', 'c'})
        self.assertEqual(counts['exported'], 3)
        self.assertEqual(exporter.run_info['discovery_errors'], [])

    def test_a_listing_that_keeps_failing_is_reported(self):
        data, top = self.account(times=99)
        exporter, _ = self.run_export(data)
        # Once more at the end, file by file: the other file of the folder is still saved.
        self.assertEqual(top.dataFiles.reads, len(core.LISTING_PAUSES) + 2)
        self.assertEqual(set(self.entries(exporter)), {'a'})
        self.assertEqual([p.get('items') for p in exporter.run_info['discovery_errors']], [1, None])

    def test_other_errors_are_not_tried_again(self):
        data, top = self.account(times=99, error='3 : no access')
        exporter, _ = self.run_export(data)
        self.assertEqual(top.dataFiles.reads, 2)  # listed, then file by file
        self.assertEqual(set(self.entries(exporter)), {'a'})
        self.assertEqual([p.get('items') for p in exporter.run_info['discovery_errors']], [1, None])

    def test_hubs_projects_inventory_and_folder_ids(self):
        data, top = self.account(times=1)
        hub = data.dataHubs.item(0)
        hub.dataProjects = Flaky(hub.dataProjects.items, 1)
        data.dataHubs = Flaky([hub], 1)
        listing = inventory(data, NS(write=lambda line: None))
        self.assertEqual((listing['counts']['files'], listing['counts']['unreadable']), (3, 0))
        top.dataFolders.reads = 0
        self.assertEqual([part['id'] for part in find_folder(top, 'inner')], ['inner'])


if __name__ == '__main__':
    unittest.main()
