"""Documents left open in Fusion: after each item and at the end of a run, the add-in closes the
documents it opened or caused to be opened (linked designs, late ones, other versions), never
one that was open when the run began, and never leaves an extra empty "Untitled" it could close."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
from fusion_bulk_export import report
from fusion_bulk_export.core import Exporter

fake.install()
from fusion_bulk_export import fusion  # noqa: E402
from fusion_bulk_export.fusion import FusionAdapter  # noqa: E402

# adsk.doEvents calls a plain design export makes before its cleanup (FusionAdapter.lap after
# reading links, opening, reading products, inspecting, .f3d, STEP and other formats): a late
# linked design timed after them opens only after the item's own cleanup.
ITEM_YIELDS = 7


class Base(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.documents = fake.Documents()
        self.documents.cascade = False  # Fusion keeps linked designs open after their assembly closes
        self.app = NS(documents=self.documents)
        self.adapter = FusionAdapter(self.app)
        for kept in (fusion.LEFT_OPEN, fusion.BROKEN, fake.PENDING):
            kept.clear()
            self.addCleanup(kept.clear)
        # adsk.doEvents does Fusion's late work (fake.do_events: one pending step per call).
        events = patch.object(fusion.adsk, 'doEvents', fake.do_events)
        events.start()
        self.addCleanup(events.stop)

    def run_export(self, files, **kwargs):
        exporter = Exporter(self.root, self.adapter)
        counts = exporter.run(fake.data(files), **kwargs)
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        return exporter, counts

    def user_has_open(self, file, modified=False):
        document = fake.Document(file, self.documents)
        document.isModified = modified
        self.documents.items.append(document)
        return document

    def statuses(self):
        return [entry['status'] for entry in self.manifest['entries']]


class ItemCleanupTests(Base):
    def check_shared_tree_opens(self, cascade):
        # One root, two subassemblies, each referencing the same twenty parts.
        # Count actual document creations, including implicit linked opens; calls
        # to documents.open alone miss most of the cost.
        self.documents.cascade = cascade
        parts = [fake.File('Part', 'part-%d' % index) for index in range(20)]
        subs = [fake.File('Subassembly', 'sub-%d' % index) for index in range(2)]
        for sub in subs:
            sub.childReferences = fake.Collection(*parts)
        root = fake.File('Assembly', 'root')
        root.childReferences = fake.Collection(*subs)
        files = [root] + subs + parts

        _, counts = self.run_export(files)

        self.assertEqual(counts['exported'], 23)
        self.assertEqual([file.calls for file in files], [1] * 23)
        self.assertEqual(len(root.documents), 1)
        self.assertEqual([len(sub.documents) for sub in subs], [2, 2])
        self.assertEqual([len(part.documents) for part in parts], [4] * 20)
        self.assertEqual(sum(len(file.documents) for file in files), 85)
        self.assertEqual(self.documents.items, [])
        self.assertTrue(all(document.closed for file in files for document in file.documents))

    def test_shared_tree_open_count_with_cascading_close(self):
        self.check_shared_tree_opens(cascade=True)

    def test_shared_tree_open_count_with_links_left_loaded(self):
        self.check_shared_tree_opens(cascade=False)

    def test_a_link_to_another_version_of_an_open_design_is_closed_and_the_users_is_not(self):
        part = fake.File('Part', 'part', version=3)
        mine = self.user_has_open(part)
        assembly = fake.File('Assembly', 'assembly')
        assembly.childReferences = fake.Collection(fake.File('Part', 'part', version=2))  # pinned to v2
        exporter, counts = self.run_export([assembly])
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(self.documents.items, [mine])
        self.assertEqual((mine.closed, mine.closes), (False, []))
        self.assertEqual((exporter.run_info['documents_at_start'], exporter.run_info['documents_at_end']), (1, 1))

    def test_a_link_inside_a_linked_design_is_closed(self):
        child = fake.File('Sub-assembly', 'sub', references=1)
        assembly = fake.File('Assembly', 'assembly')
        assembly.childReferences = fake.Collection(child)
        _, counts = self.run_export([assembly])
        self.assertEqual(counts['exported'], 1)
        nested = child.childReferences.item(0).documents
        self.assertEqual(len(nested), 1)  # Fusion opened it, with the linked design
        self.assertTrue(nested[0].closed)
        self.assertEqual(self.documents.items, [])

    def test_a_linked_design_fusion_opens_a_moment_later_is_closed_with_its_item(self):
        assembly = fake.File('Assembly', 'assembly', references=2)
        assembly.lazy_references = 0  # at the first doEvents
        exporter, _ = self.run_export([assembly])
        self.assertEqual(len(assembly.childReferences.item(0).documents), 1)
        self.assertEqual(self.documents.items, [])
        self.assertEqual(exporter.run_info['closed_leftovers'], 0)

    def test_a_linked_design_opened_after_its_item_is_closed_later_in_the_run(self):
        assembly, other = fake.File('Assembly', 'assembly', references=1), fake.File('Other', 'other')
        assembly.lazy_references = ITEM_YIELDS + fusion.SETTLE_DOCUMENTS + 1  # after the item's own cleanup
        _, counts = self.run_export([assembly, other])
        self.assertEqual(counts['exported'], 2)
        self.assertEqual(len(assembly.childReferences.item(0).documents), 1)
        self.assertEqual(self.documents.items, [])

    def test_a_linked_design_opened_after_the_last_item_is_closed_as_the_run_ends(self):
        assembly = fake.File('Assembly', 'assembly', references=1)
        assembly.lazy_references = ITEM_YIELDS + fusion.SETTLE_DOCUMENTS + 1
        exporter, _ = self.run_export([assembly])
        self.assertEqual(len(assembly.childReferences.item(0).documents), 1)
        self.assertEqual(self.documents.items, [])
        self.assertEqual((exporter.run_info['documents_at_end'], exporter.run_info['closed_leftovers']), (0, 1))
        self.assertIn('left open by the run and closed: 1', (self.root / 'export.log').read_text(encoding='utf-8'))

    def test_a_linked_design_still_open_from_an_earlier_item_is_exported_from_a_fresh_copy(self):
        # Fusion marks the linked design modified as it opens it: that is no reason to fail it
        # as "open in Fusion with unsaved changes" when it comes up as an item of its own.
        assembly = fake.File('Assembly', 'assembly', references=1)
        child = assembly.childReferences.item(0)
        child.modified_on_open = True
        assembly.lazy_references = ITEM_YIELDS + fusion.SETTLE_DOCUMENTS + 1
        _, _counts = self.run_export([assembly, child])
        self.assertEqual(self.statuses(), ['done', 'done'], self.manifest['entries'])
        self.assertEqual(self.documents.items, [])

    def test_an_error_during_the_export_leaves_nothing_open(self):
        assembly = fake.File('Assembly', 'assembly', references=2)
        assembly.childReferences.item(0).childReferences = fake.Collection(fake.File('Deep', 'deep'))
        assembly.failures = 10 ** 6
        _, counts = self.run_export([assembly])
        self.assertEqual(counts['failed'], 1)
        self.assertEqual(self.documents.items, [])

    def test_a_shown_linked_design_nobody_changed_is_closed_a_changed_one_is_not(self):
        self.documents.shown_references = True
        assembly = fake.File('Assembly', 'assembly', references=2)
        changed = assembly.childReferences.item(1)
        changed.modified_on_open = True
        self.run_export([assembly])
        self.assertEqual([document.dataFile.id for document in self.documents.items], [changed.id])

    def test_documents_open_when_the_run_began_are_never_closed(self):
        part, other = fake.File('Part', 'part'), fake.File('Other', 'other', references=1)
        mine = self.user_has_open(part)
        edited = fake.LocalDocument('Untitled', self.documents, parts=2)
        edited.isModified = True
        empty = fake.LocalDocument('Untitled(1)', self.documents)  # empty, but the user's
        hidden = fake.Document(fake.File('Script work', 'elsewhere'), self.documents, visible=False)
        self.documents.items += [edited, empty, hidden]
        before = list(self.documents.items)
        exporter, counts = self.run_export([part, other])
        self.assertEqual(counts['exported'], 2)
        self.assertEqual(self.documents.items, before)
        self.assertTrue(all(not document.closes for document in before))
        self.assertEqual((exporter.run_info['documents_at_start'], exporter.run_info['documents_at_end'],
                          exporter.run_info['closed_leftovers']), (4, 4, 0))

    def test_the_users_document_saved_as_a_new_version_during_the_run_is_never_closed(self):
        part = fake.File('Part', 'part')
        mine = self.user_has_open(part)
        other = fake.File('Other', 'other')
        original = other.on_close

        def saved(document):  # the user saves their design while the export runs
            mine.dataFile = fake.File('Part', 'part', version=4)
        other.on_close = saved
        self.run_export([other])
        other.on_close = original
        self.assertIn(mine, self.documents.items)
        self.assertEqual(mine.closes, [])


class UserDocumentTests(Base):
    def test_duplicate_open_document_with_unsaved_changes_blocks_export(self):
        part = fake.File('Part', 'part')
        clean = self.user_has_open(part)
        edited = self.user_has_open(part, modified=True)
        exporter, counts = self.run_export([part])
        self.assertEqual(counts['failed'], 1)
        report.write(exporter, counts)
        reason = 'open in Fusion with unsaved changes; save or close it, then run again.'
        self.assertIn(reason, (self.root / 'index.html').read_text(encoding='utf-8'))
        self.assertIn(reason, report.summary_text(counts, exporter.run_info, self.manifest, self.root))
        self.assertEqual((clean.closes, edited.closes), ([], []))

    def test_duplicate_open_document_at_older_version_blocks_export(self):
        part = fake.File('Part', 'part', version=2)
        clean = self.user_has_open(part)
        old = self.user_has_open(fake.File('Part', 'part', version=1))
        exporter, counts = self.run_export([part])
        self.assertEqual(counts['failed'], 1)
        report.write(exporter, counts)
        reason = 'Another version of this design is open in Fusion; close it, then run again.'
        self.assertIn(reason, (self.root / 'index.html').read_text(encoding='utf-8'))
        self.assertIn(reason, report.summary_text(counts, exporter.run_info, self.manifest, self.root))
        self.assertEqual((clean.closes, old.closes), ([], []))

    def test_document_opened_by_user_between_items_is_not_closed(self):
        first, later = fake.File('First', 'first'), fake.File('Later', 'later')
        opened = []
        first.on_close = lambda document: opened.append(self.user_has_open(later))
        _, counts = self.run_export([first, later])
        self.assertEqual(counts['exported'], 2)
        self.assertEqual(opened[0].closes, [])
        self.assertIn(opened[0], self.documents.items)

    def test_two_clean_open_copies_are_kept(self):
        part = fake.File('Part', 'part')
        copies = [self.user_has_open(part), self.user_has_open(part)]
        _, counts = self.run_export([part])
        self.assertEqual(counts['exported'], 1)
        self.assertEqual(self.documents.items, copies)
        self.assertTrue(all(not document.closes for document in copies))

    def test_cancel_keeps_the_active_user_document(self):
        mine = self.user_has_open(fake.File('Part', 'part'))
        self.app.activeDocument = mine
        mine.activate = lambda: self.fail('user document activated')
        exporter, _ = self.run_export([mine.dataFile], cancelled=lambda: True)
        self.assertTrue(exporter.run_info['canceled'])
        self.assertIs(self.app.activeDocument, mine)
        self.assertEqual(mine.closes, [])

    def test_active_clean_document_is_reused_without_activation(self):
        part = fake.File('Part', 'part')
        mine = self.user_has_open(part)
        self.app.activeDocument = mine
        mine.activate = lambda: self.fail('user document activated')
        _, counts = self.run_export([part])
        self.assertEqual(counts['exported'], 1)
        self.assertIs(self.app.activeDocument, mine)
        self.assertEqual(mine.closes, [])

    def test_unsaved_active_document_is_not_changed_after_failure(self):
        part = fake.File('Part', 'part')
        mine = self.user_has_open(part, modified=True)
        self.app.activeDocument = mine
        mine.activate = lambda: self.fail('user document activated')
        _, counts = self.run_export([part])
        self.assertEqual(counts['failed'], 1)
        self.assertIs(self.app.activeDocument, mine)
        self.assertTrue(mine.isModified)
        self.assertEqual(mine.closes, [])


class UntitledTests(Base):
    def test_fusion_replacing_its_empty_start_tab_leaves_one_untitled_that_is_kept(self):
        self.documents.untitled = 'replace'
        start = fake.LocalDocument('Untitled', self.documents)
        self.documents.items.append(start)
        exporter, counts = self.run_export([fake.File('Part', 'part'), fake.File('Other', 'other')])
        self.assertEqual(counts['exported'], 2)
        self.assertEqual(start.closes, [])  # Fusion closed it, not the add-in
        names = [document.name for document in self.documents.items]
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith('Untitled('))
        self.assertEqual(self.documents.items[0].closes, [])  # the only shown document: Fusion would make another
        self.assertEqual((exporter.run_info['documents_at_start'], exporter.run_info['documents_at_end'],
                          exporter.run_info['closed_leftovers']), (1, 1, 0))

    def test_an_untitled_fusion_makes_when_a_hidden_active_document_closes_is_closed(self):
        self.documents.untitled = 'extra'
        start = fake.LocalDocument('Untitled', self.documents)
        mine = self.user_has_open(fake.File('Mine', 'mine'))
        self.documents.items.insert(0, start)
        exporter, counts = self.run_export([fake.File('Part', 'part'), fake.File('Other', 'other')])
        self.assertEqual(counts['exported'], 2)
        self.assertEqual(self.documents.made, 2)  # one per closed hidden design
        self.assertEqual(self.documents.items, [start, mine])
        self.assertEqual((start.closes, mine.closes), ([], []))
        self.assertEqual((exporter.run_info['documents_at_start'], exporter.run_info['documents_at_end'],
                          exporter.run_info['closed_leftovers']), (2, 2, 2))

    def test_an_untitled_with_something_in_it_is_never_closed(self):
        self.documents.untitled = 'extra'
        mine = self.user_has_open(fake.File('Mine', 'mine'))
        original = self.documents.add_untitled

        def drawn_in():  # the user sketched in the new Untitled before the run ended
            document = original()
            document.products = fake.LocalDocument(parts=1).products
            return document
        self.documents.add_untitled = drawn_in
        self.run_export([fake.File('Part', 'part')])
        self.assertEqual(len(self.documents.items), 2)
        self.assertIn(mine, self.documents.items)

    def test_outside_a_run_nothing_is_swept(self):
        self.assertEqual(self.adapter.finish_run(), (0, 0))


if __name__ == '__main__':
    unittest.main()
