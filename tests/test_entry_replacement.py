"""Replacing records should not shift the whole manifest for each file."""
import unittest
from fusion_bulk_export.core import Exporter


class ReplacementTests(unittest.TestCase):
    def exporter(self, entries):
        exporter = Exporter.__new__(Exporter)
        exporter.manifest = {'entries': entries}
        return exporter

    def entry(self, key, identity='a', path='a'):
        return dict(key=key, id=identity, kind='file', files=[dict(path=path)])

    def test_repeated_versions_reuse_slot_and_keep_unrelated_entries(self):
        old, unrelated = self.entry('1'), self.entry('other', 'other')
        exporter = self.exporter([old, unrelated])
        entries = {e['key']: e for e in exporter.manifest['entries']}
        for version in range(2, 8):
            new = self.entry(str(version))
            exporter.manifest['entries'].append(new)
            entries[new['key']] = new
            exporter.drop_replaced(new, entries)
            self.assertEqual(exporter.manifest['entries'], [new, unrelated])
            self.assertEqual(set(entries), {str(version), 'other'})

    def test_same_version_retry_updates_file_index(self):
        old = self.entry('1')
        exporter = self.exporter([old])
        exporter.drop_replaced(old, {'1': old})
        retry = self.entry('1')
        exporter.replace_entry(old, retry)
        new = self.entry('2')
        exporter.manifest['entries'].append(new)
        entries = {'1': retry, '2': new}
        exporter.drop_replaced(new, entries)
        self.assertEqual(exporter.manifest['entries'], [new])
        self.assertEqual(entries, {'2': new})

    def test_historical_overlaps_keep_nonoverlapping_paths(self):
        first, second, kept = self.entry('1'), self.entry('2'), self.entry('3', path='elsewhere')
        new = self.entry('4')
        exporter = self.exporter([first, second, kept, new])
        entries = {e['key']: e for e in exporter.manifest['entries']}
        exporter.drop_replaced(new, entries)
        self.assertEqual(exporter.manifest['entries'], [kept, new])
        exporter.replace_entry(new, self.entry('4'))
