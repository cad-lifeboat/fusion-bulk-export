"""Large synthetic reports retain their facts without rebuilding sorted indexes."""
from unittest import TestCase, mock

from tests import fake_adsk
fake_adsk.install()
from fusion_bulk_export import report


def manifest_of(count):
    entries = []
    for number in range(count):
        entry = dict(id=str(number), name='Synthetic %05d' % number,
                     hub='Synthetic hub', project='Synthetic project',
                     path=['Folder %d' % (number % 100)], version=1,
                     status='failed' if number < count // 10 else 'done', files=[])
        if entry['status'] == 'done':
            entry['files'] = [dict(path='synthetic/%d.%s' % (number, ext), role=role,
                                   sha256='a' * 64, bytes=100)
                              for ext, role in [('f3d', 'archive'), ('step', 'step')]]
        else:
            entry['error'] = 'Synthetic failure'
        if count // 10 <= number < count // 10 + count // 4:
            entry['references'] = [dict(id=str(count - 1), name='Synthetic part')]
        entries.append(entry)
    return dict(entries=entries)


class LargeReportTests(TestCase):
    def test_counts_and_single_index_build(self):
        for count in (200, 20000):
            with self.subTest(count=count), mock.patch.object(
                    report, 'items', wraps=report.items) as items, mock.patch.object(
                    report, 'inserted_designs', wraps=report.inserted_designs) as assemblies:
                page = report.render_html(manifest_of(count), {}, {})
                self.assertEqual(items.call_count, 1)
                self.assertEqual(assemblies.call_count, 1)
                self.assertEqual(page.count('<tr><td class="failed">'), count // 10)
                self.assertEqual(page.count('<tr><td class="done">'), count - count // 10)
                self.assertEqual(page.count('<br>Inserted: '), count // 4)
                self.assertEqual(page.count('Synthetic failure'), count // 10)
                self.assertEqual(page.count('<th scope="col">'), 6)
                self.assertIn('<html lang="en">', page)
                self.assertIn('aria-label="View"', page)
                self.assertIn('id="list-view"', page)
                self.assertIn('id="picture-view" hidden', page)
                self.assertEqual(page.count('class="card"'), count)

    def test_reused_summary_matches_standalone(self):
        manifest = manifest_of(200)
        assemblies = report.inserted_designs(manifest)
        rows = report.items(manifest, {}, assemblies)
        expected = report.summary({}, {}, manifest, '')
        self.assertEqual(report.summary({}, {}, manifest, '', item_rows=rows,
                                        assemblies=assemblies), expected)

    def test_empty_indexes_are_reused(self):
        with mock.patch.object(report, 'items', wraps=report.items) as items, mock.patch.object(
                report, 'inserted_designs', wraps=report.inserted_designs) as assemblies:
            report.render_html(dict(entries=[]), {}, {})
            self.assertEqual(items.call_count, 1)
            self.assertEqual(assemblies.call_count, 1)
