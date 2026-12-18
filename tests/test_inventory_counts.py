"""Incremental inventory count regressions with synthetic data."""
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export.autorun import inventory


class InventoryCountTests(unittest.TestCase):
    def test_repeated_project_identity_replaces_counts_and_keeps_snapshots(self):
        data = fake.data()
        data.dataHubs.item(0).dataProjects = fake.Collection(
            NS(id='same', name='First', rootFolder=fake.folder(files=[fake.File()])),
            NS(id='same', name='Second', rootFolder=fake.folder(files=[])))
        snapshots = []
        with patch('fusion_bulk_export.autorun.atomic_write',
                   side_effect=lambda path, value: snapshots.append(value['counts'])):
            result = inventory(data, NS(write=lambda line: None), output=Path('.'))
        self.assertEqual([s['files'] for s in snapshots], [1, 0, 0])
        self.assertEqual([s['designs'] for s in snapshots], [1, 0, 0])
        self.assertEqual([s['projects'] for s in snapshots], [1, 1, 1])
        self.assertEqual(result['counts'], snapshots[-1])
