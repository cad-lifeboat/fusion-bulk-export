"""index.html / index.csv, the end-of-run summary text and the opener."""
import os
import csv
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import report


def entry(name, status, error=None, files=(), path=()):
    return dict(hub='Hub', project='Proj', path=list(path), name=name, version=2, status=status, error=error,
                files=[dict(path=p, sha256='x', bytes=1) for p in files])


def rows_of(table):
    return list(csv.DictReader(io.StringIO(Path(table).read_text(encoding='utf-8-sig'))))


class ReportTests(unittest.TestCase):
    def test_move_and_rename_notes_show_only_error_types(self):
        items = [dict(entry('Example', 'done'), rename_error='PermissionError'),
                 dict(entry('Example', 'done'), relocate_error='PRIVATE_MARKER: Permission denied')]
        manifest = dict(entries=items)
        rows = report.items(manifest)
        self.assertIn('PermissionError', rows[0]['note'])
        self.assertIn('OSError', rows[1]['note'])
        page = report.render_html(manifest, {}, {})
        self.assertIn('Could not rename files (PermissionError)', page)
        self.assertIn('Could not move files (OSError)', page)
        self.assertNotIn('PRIVATE_MARKER', page)
        table = report.render_csv(manifest, {})
        self.assertIn('Could not rename files (PermissionError)', table)
        self.assertIn('Could not move files (OSError)', table)
        self.assertNotIn('PRIVATE_MARKER', table)

    def test_last_run_pauses(self):
        run = dict(stall_max_seconds=8.25, stalls_over_5s=2)
        manifest = dict(entries=[], runs=[run])
        line = 'Fusion paused at most 8.2 s; 2 times over 5 s (Not Responding)'
        self.assertIn(line, report.render_html(manifest, run, {}))
        self.assertIn(line, report.render_html(dict(entries=[]), run, {}))
        manifest['runs'].append({})
        self.assertNotIn('Fusion paused', report.render_html(manifest, run, {}))
        self.assertNotIn('Fusion paused', report.render_html(dict(entries=[]), {}, {}))

    def test_last_run_timing(self):
        run = dict(step_designs=4, step_seconds=dict(open=40, step=20, f3d=4, close=4))
        manifest = dict(entries=[], runs=[run])
        page = report.render_html(manifest, run, {})
        self.assertIn('Time per design (last run, 4 designs): 17.0 s: opening 10.0 s, '
                      'STEP 5.0 s, .f3d 1.0 s, and other 1.0 s', page)
        manifest['runs'].append({})
        self.assertNotIn('Time per design', report.render_html(manifest, {}, {}))
        self.assertNotIn('Time per design', report.render_html(dict(entries=[]), {}, {}))
        manifest['runs'][-1] = dict(step_designs=0, step_seconds={})
        self.assertNotIn('Time per design', report.render_html(manifest, {}, {}))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = dict(entries=[
            entry('Good <b>', 'done', files=['Hub/Proj/Größen/Good _b_ v2.f3d', 'Hub/Proj/Größen/Good _b_ v2.step'],
                  path=['Größen']),
            entry('Drawing', 'skipped', 'Not a Fusion design: f2d'),
            entry('Bad', 'failed', 'Synthetic export failure'),
            entry('Open one', 'failed', 'This design is open in Fusion with unsaved changes; save or close it'),
        ])
        self.run_info = dict(finished='2026-01-01T00:00:00+00:00', cancelled=False, stopped_reason=None,
                             discovery_errors=[dict(path=['Hub', 'Proj', 'Locked'], error='No access')],
                             counts=dict(exported=1, up_to_date=0, files=0, skipped=1, failed=2))

    def write(self):
        exporter = NS(root=self.root, manifest=self.manifest, run_info=self.run_info)
        return report.write(exporter)

    def test_html_lists_failures_first_with_next_step_and_relative_links(self):
        page, _ = self.write()
        text = page.read_text(encoding='utf-8')
        self.assertLess(text.index('Synthetic export failure'), text.index('Not a Fusion design'))
        self.assertLess(text.index('No access'), text.index('Not a Fusion design'))
        self.assertIn('Save or close this design in Fusion', text)
        self.assertIn('href="Hub/Proj/Gr%C3%B6%C3%9Fen/Good%20_b_%20v2.f3d"', text)
        self.assertIn('Good &lt;b&gt; v2', text)
        self.assertEqual(text.count('<script'), 1)  # the view toggle's own, inline
        self.assertNotIn('http', text)
        self.assertIn('prefers-color-scheme: dark', text)
        self.assertIn('Failed: <b>2</b>', text)

    def test_problem_opening_for_every_stop_code(self):
        from fusion_bulk_export.errors import NEXT_STEP
        for code, action in NEXT_STEP.items():
            with self.subTest(code=code):
                run = dict(stopped_code=code, stopped_reason='Synthetic stop.',
                           step_designs=1, step_seconds=dict(open=2))
                manifest = dict(entries=[entry('Example', 'failed', 'Synthetic failure')])
                page = report.render_html(manifest, run, dict(failed=1))
                from html import escape
                self.assertEqual(page.count('Synthetic stop.'), 1)
                self.assertEqual(page.count(escape(action)), 1)
                self.assertLess(page.index(escape(action)), page.index('Time per design'))
                opening = page.split('In this folder:')[0]
                self.assertNotIn('Export again to retry', opening)

    def test_problem_opening_explains_failures_links_folders_and_warnings(self):
        from html import escape
        cases = [
            (entry('Example', 'failed', 'Synthetic failure'), {},
             '1 item failed to export.', report.next_step('failed', 'Synthetic failure')),
            (entry('Example', 'failed', 'A linked design is missing'), {},
             '1 item failed to export.', report.next_step('failed', 'A linked design is missing')),
            (entry('Example', 'done'), dict(discovery_errors=[dict(path=[], error='No access')]),
             '1 folder could not be read.', report.next_step('unreadable', '')),
            (dict(entry('Example', 'done'), warnings=['STEP has no bodies']), {},
             '1 item exported with warnings.', report.WARNING_STEP),
        ]
        for item, run, reason, action in cases:
            with self.subTest(reason=reason, action=action):
                page = report.render_html(dict(entries=[item]), run, {})
                opening = page.split('In this folder:')[0]
                self.assertEqual(opening.count(escape(reason)), 1)
                self.assertEqual(opening.count(escape(action)), 1)
                self.assertLess(opening.index(escape(reason)), opening.index(escape(action)))
        manifest = dict(entries=[entry('Example', 'failed'), entry('Second', 'failed')])
        opening = report.render_html(manifest, {}, {}).split('In this folder:')[0]
        self.assertEqual(opening.count(escape(report.next_step('failed', ''))), 1)

    def test_failure_categories_escape_reason_and_keep_csv_text(self):
        from html import escape
        reasons = ['unsaved changes', 'close this design', 'disk is full', 'no space',
                   'linked design is missing', 'Synthetic failure', 'electronics',
                   'may 2026', 'electronics option', 'drawing', 'not a fusion design',
                   'no fusion design', 'not a fusion document', 'cannot export this file type',
                   'offers no export', 'download', 'not saved']
        payload = '<img src=x onerror="alert(1)">& שלום 😀'
        for status in ('failed', 'crashed', 'unsupported', 'skipped', 'unreadable'):
            for reason in reasons:
                value = reason + payload
                manifest = dict(entries=[entry(payload, status, value)])
                page = report.render_html(manifest, {}, {})
                self.assertNotIn(payload, page)
                self.assertIn(escape(value), page)
                rows = list(csv.DictReader(io.StringIO(report.render_csv(manifest, {}))))
                self.assertEqual(rows[0]['reason'], value)
                self.assertEqual(rows[0]['next_step'], report.next_step(status, value))

    def test_csv_has_one_row_per_item(self):
        _, table = self.write()
        rows = list(csv.DictReader(io.StringIO(table.read_text(encoding='utf-8-sig'))))
        self.assertEqual([r['status'] for r in rows], ['failed', 'failed', 'unreadable', 'skipped', 'done'])
        self.assertEqual(rows[-1]['step'], 'Hub/Proj/Größen/Good _b_ v2.step')
        self.assertEqual(rows[-1]['folder'], 'Größen')

    def test_csv_neutralizes_formula_prefixes_in_every_row_kind(self):
        for prefix in ('=', '+', '-', '@', '\t', '\r', '\n'):
            value = prefix + '1,"雪"\nnext'
            current = entry(value, 'failed', value, path=[value])
            current.update(hub=value, project=value)
            older = entry(value, 'moved', path=[value])
            library = dict(kind='tool_library', name=value, status='failed',
                           folder=[value], location=value, error=value, path=value)
            rows = list(csv.DictReader(io.StringIO(report.render_csv(
                dict(entries=[current, older], tool_libraries=[library]), {}))))
            for row in rows:
                self.assertEqual(row['design'], "'" + value)
                self.assertEqual(row['folder'], "'" + value)
            self.assertEqual(rows[0]['reason'], "'" + value)
            self.assertEqual(rows[0]['hub'], "'" + value)
            self.assertEqual(rows[0]['project'], "'" + value)
            self.assertEqual(rows[-1]['location'], "'" + value)
            self.assertEqual(rows[-1]['file'], "'" + value)

    def test_csv_design_timings_and_missing_values(self):
        slow = entry('Slow', 'done')
        slow.update(slow_seconds=90, step_seconds=dict(step=60.5, open=20))
        failed = entry('Failed', 'failed')
        failed.update(slow_seconds=80, step_seconds=dict(step=30, open=30))
        drawing = entry('Drawing', 'done')
        drawing.update(kind='drawing', slow_seconds=90)
        old = entry('Older', 'moved')
        library = dict(name='Library', status='done')
        manifest = dict(entries=[slow, failed, drawing, old, entry('Quick', 'done')],
                        tool_libraries=[library])
        rows = list(csv.DictReader(io.StringIO(report.render_csv(manifest, {}))))
        by_name = {row['design']: row for row in rows}
        self.assertEqual((by_name['Slow']['export_seconds'], by_name['Slow']['slowest_step']),
                         ('90', 'step'))
        self.assertEqual((by_name['Failed']['export_seconds'], by_name['Failed']['slowest_step']),
                         ('80', 'open'))  # Ties use alphabetical order.
        for name in ('Drawing', 'Older', 'Quick', 'Library'):
            self.assertEqual(by_name[name]['export_seconds'], '')
            self.assertEqual(by_name[name]['slowest_step'], '')
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))

    def test_csv_escapes_step_names(self):
        for prefix in ('=', '+', '-', '@'):
            item = entry('Example', 'done')
            item.update(slow_seconds=90, step_seconds={prefix + 'step': 80})
            row = next(csv.DictReader(io.StringIO(report.render_csv(dict(entries=[item]), {}))))
            self.assertEqual(row['slowest_step'], "'" + prefix + 'step')

    def test_hostile_names_are_text_and_links_round_trip(self):
        from html import escape
        from html.parser import HTMLParser
        from urllib.parse import unquote, urlsplit
        name = '<script>alert(1)</script>&"` javascript:alert(1) 雪\u202e\u200b' + "'" + 'x' * 10000
        path = 'javascript:part/#?% space/雪`"' + "'" + '.f3d'
        item = entry(name, 'done', files=[path], path=[name])
        item.update(hub=name, project=name, thumbnail=dict(path=path))
        page = report.render_html(dict(entries=[item]), {}, {})
        self.assertIn(escape(name), page)
        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.links = []
            def handle_starttag(self, tag, attrs):
                self.links.extend(v for k, v in attrs if k in ('href', 'src'))
        parsed = Links()
        parsed.feed(page)
        self.assertEqual(len(parsed.links), 5)  # list: picture, file; pictures: picture twice, file
        for url in parsed.links:
            self.assertEqual(urlsplit(url).scheme, '')
            self.assertEqual(urlsplit(url).fragment, '')
            self.assertEqual(urlsplit(url).query, '')
            self.assertEqual(unquote(url), path)
        self.assertNotIn('<script>', page)

    def test_file_links_open_the_saved_file(self):
        from html.parser import HTMLParser
        from urllib.parse import urljoin, urlsplit
        from urllib.request import url2pathname

        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                if tag == 'a':
                    self.urls.extend(value for key, value in attrs if key == 'href')

        # Synthetic names only; include a literal percent escape to catch double decoding.
        # Windows file names cannot hold '?', so the export never writes one there.
        question = '' if os.name == 'nt' else ' ?'
        paths = ['Hub/Proj/space # %%%s 雪.f3d' % question, 'Hub/Proj/literal%23.f3d']
        for number, path in enumerate(paths):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bytes([number]))
        page = report.render_html(dict(entries=[entry('Synthetic', 'done', files=paths)]), {}, {})
        parsed = Links()
        parsed.feed(page)
        self.assertEqual(len(parsed.urls), 4)  # List and picture views.
        for url, path in zip(parsed.urls, paths * 2):
            self.assertEqual(urlsplit(url).scheme, '')
            self.assertFalse(urlsplit(url).query or urlsplit(url).fragment)
            self.assertNotIn(' ', url)
            resolved = urlsplit(urljoin((self.root / 'index.html').as_uri(), url))
            self.assertEqual(Path(url2pathname(resolved.path)), self.root / path)
            self.assertEqual(Path(url2pathname(resolved.path)).read_bytes(), (self.root / path).read_bytes())

    def test_optional_problem_and_link_sections(self):
        plain = entry('Synthetic', 'done')
        failed = entry('Synthetic failure', 'failed', 'Synthetic reason')
        assembly = entry('Synthetic assembly', 'done')
        assembly.update(id='assembly', references=[dict(id='missing', name='Synthetic part')])
        for entries, has_failure, has_links in [
                ([], False, False), ([plain], False, False),
                ([failed], True, False), ([assembly], False, True),
                ([failed, assembly], True, True)]:
            with self.subTest(count=len(entries), failure=has_failure, links=has_links):
                page = report.render_html(dict(entries=entries), {}, {})
                self.assertEqual('class="stop"' in page, has_failure)
                self.assertEqual('Synthetic reason' in page, has_failure)
                self.assertEqual('<h2>Assemblies with inserted designs</h2>' in page, has_links)
                self.assertEqual('No items to list.' in page, not entries)
                if not entries:
                    self.assertNotIn('<script', page)
                    self.assertTrue(page.endswith('</body></html>\n'))

    def test_results_escape_names_in_text_and_attributes(self):
        from html import escape
        from fusion_bulk_export import results
        name = '<img src=x onerror=alert(1)>"&`\u202e\u200b' + "'"
        page = results.render(dict(headline=name, rows=[[name, 1]],
                                   failures=[dict(name=name, reason=name)],
                                   notes=[name], output=name, report=name))
        self.assertIn('title="%s"' % escape(name), page)
        self.assertIn('data-path="%s"' % escape(name), page)
        self.assertNotIn('<img', page)

    def test_csv_written_with_bom_and_round_trips_unicode(self):
        self.manifest = dict(entries=[entry('雪,"quoted"\nnext', 'failed')])
        _, table = self.write()
        self.assertTrue(table.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertEqual(rows_of(table)[0]['design'], '雪,"quoted"\nnext')

    def test_csv_twenty_thousand_rows_match_saved_manifest(self):
        # All names and paths here are synthetic. Read with newline='' so embedded
        # CR, LF, and CRLF are checked without universal-newline translation.
        names = ['comma,name', 'quote"name', 'line\nname', 'line\rname',
                 'line\r\nname', 'tab\tname', '\tname', '=1+1', '+1+1', '-1+1', '@SUM(1)',
                 '\n=1+1', '\r=1+1', '\r\n=1+1', '\t=1+1',
                 '雪 العربية Ελληνικά 😀']
        self.manifest = dict(entries=[
            entry(names[n % len(names)] + str(n), 'failed', 'Synthetic failure',
                  path=[names[n % len(names)]])
            for n in range(20000)])
        self.run_info = dict(counts=dict(failed=20000))
        manifest_path = self.root / 'manifest.json'
        manifest_path.write_text(json.dumps(self.manifest), encoding='utf-8')
        saved = json.loads(manifest_path.read_text(encoding='utf-8'))
        page, table = self.write()
        html_data = page.read_bytes()
        # Measured at 8,823,809 bytes for these 20,000 synthetic rows.
        # Allow layout changes while catching accidental repeated page content.
        self.assertLess(len(html_data), 12 * 1024 * 1024)
        text = html_data.decode('utf-8')
        self.assertIn('Failed: <b>20000</b>', text)
        self.assertIn('In this folder: 0 designs exported, 20000 failed, 0 skipped', text)
        self.assertEqual(text.count('<script'), 1)
        from html import escape
        for item in saved['entries'][::1000]:
            self.assertIn(escape(item['name']), text)
        data = table.read_bytes()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        with table.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream)
            columns = next(reader)
            raw_rows = list(reader)
        for row in raw_rows:
            self.assertEqual(len(row), len(columns))
        rows = [dict(zip(columns, row)) for row in raw_rows]
        self.assertEqual(len(rows), len(saved['entries']))
        self.assertEqual(sum(r['status'] == 'failed' for r in rows),
                         sum(e['status'] == 'failed' for e in saved['entries']))
        by_name = {r['design']: r for r in rows}
        self.assertEqual(len(by_name), 20000)
        for item in saved['entries']:
            def protected(value):
                return "'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r', '\n')) else value
            expected = dict.fromkeys(columns, '')
            expected.update(status='failed', hub='Hub', project='Proj',
                            folder=protected(item['path'][0]), design=protected(item['name']),
                            version='2', reason='Synthetic failure', kind='design',
                            next_step='Export again to retry; if it keeps failing, open the design in Fusion to check it.')
            self.assertEqual(by_name[expected['design']], expected)

    def test_summary_text(self):
        text = report.summary_text(self.run_info['counts'], self.run_info, self.manifest, '/out', '/out/index.html')
        self.assertTrue(text.startswith(report.NOT_COMPLETE + '\n'))  # a folder could not be read
        self.assertIn('Exported now  1\nSkipped       1\nFailed        2\n', text)
        self.assertEqual(text.count('\n- '), 3)
        self.assertIn('Run again to retry 2 failed items.', text)
        self.assertIn('1 folder could not be read', text)
        self.assertTrue(text.endswith('Folder: /out\nReport: /out/index.html'))
        info = dict(self.run_info, stopped_reason='The disk is full.', stopped_code='disk_full',
                    low_space=True, free_bytes=50 << 20, discovery_errors=[])
        text = report.summary_text(dict(exported=0, up_to_date=0, files=0, skipped=0, failed=0), info, dict(entries=[]), '/o')
        self.assertTrue(text.startswith('Stopped: The disk is full.\n'))
        self.assertIn('Free some disk space', text)
        self.assertIn('Low disk space: 50 MB free.', text)
        self.assertNotIn('Run again to retry', text)
        self.assertNotIn('Report:', text)  # not written

    def test_summary_rows_leave_out_zeros_except_exported_now(self):
        zero = dict(exported=0, up_to_date=0, files=0, files_up_to_date=0, skipped=0, failed=0)
        self.assertEqual(report.summary(zero, {}, dict(entries=[]), '/o')['rows'], [['Exported now', 0]])
        every = dict(exported=1, up_to_date=2, files=3, files_up_to_date=4, skipped=5, failed=6)
        warned = entry('Thin', 'done')
        warned['warnings'] = ['STEP has no bodies']
        rows = report.summary(every, {}, dict(entries=[warned]), '/o')['rows']
        self.assertEqual(rows, [['Exported now', 1], ['Already up to date', 2], ['Other files saved', 3],
                                ['Other files up to date', 4], ['Skipped', 5], ['Failed', 6], ['Warnings', 1]])

    def test_failure_details_match_full_report_order(self):
        manifest = dict(entries=[entry('Saved', 'done'), entry('Z', 'failed', 'reason'),
                                 entry('Skipped', 'skipped'), entry('a', 'failed'),
                                 entry('Old', 'moved')])
        run = dict(discovery_errors=[dict(path=['Hub', 'Proj', 'Folder'], error='unreadable')])
        expected = report.failures(manifest, run, rows=report.items(manifest, run))
        self.assertEqual(report.failures(manifest, run), expected)
        self.assertEqual(len(expected), 3)

    def test_summary_names_three_failures_then_counts_the_rest(self):
        manifest = dict(entries=[entry('D%d' % n, 'failed', 'reason %d' % n) for n in range(7)])
        counts = dict(exported=0, failed=7)
        data = report.summary(counts, {}, manifest, '/o')
        self.assertEqual([f['name'] for f in data['failures']], ['D0', 'D1', 'D2'])
        self.assertEqual(data['more'], 4)
        self.assertEqual(data['retry'], 'Run again to retry 7 failed items.')
        self.assertIn('\nand 4 more in the report.\n', report.text_of(data))
        exactly = report.summary(dict(exported=0, failed=3), {}, dict(entries=manifest['entries'][:3]), '/o')
        self.assertEqual((len(exactly['failures']), exactly['more']), (3, 0))
        self.assertNotIn('more in the report', report.text_of(exactly))

    def test_retry_hint_only_with_failures(self):
        none = report.summary(dict(exported=3, failed=0), {}, dict(entries=[]), '/o')
        self.assertEqual(none['retry'], '')
        self.assertNotIn('Run again to retry', report.text_of(none))
        self.assertEqual(report.summary(dict(exported=3, failed=1), {}, dict(entries=[]), '/o')['retry'],
                         'Run again to retry 1 failed item.')

    def test_summary_headlines(self):
        counts = dict(exported=0)
        self.assertEqual(report.summary(counts, {}, dict(entries=[]), '/o')['headline'], 'Finished')
        for run_info in (dict(canceled=True, cancelled=True), dict(cancelled=True), dict(canceled=True)):
            canceled = report.summary(counts, run_info, dict(entries=[]), '/o')
            self.assertEqual(canceled['headline'], 'Canceled')
            self.assertIn('Run again to carry on where it stopped.', canceled['notes'])
        stopped = report.summary(counts, dict(stopped_reason='The output folder is gone.'), dict(entries=[]), '/o')
        self.assertEqual(stopped['headline'], 'Stopped: The output folder is gone.')

    def test_summary_notes_long_paths_and_low_disk(self):
        long = entry('Deep', 'done')
        long['long_path'] = True
        data = report.summary(dict(exported=1), dict(low_space=True, free_bytes=300 << 20), dict(entries=[long]), '/o')
        self.assertIn('Low disk space: 300 MB free.', data['notes'])
        self.assertIn(report.long_paths_text(1), data['notes'])
        plain = report.summary(dict(exported=1), {}, dict(entries=[entry('Short', 'done')]), '/o')
        self.assertEqual(plain['notes'], [])

    def test_warnings_in_report_csv_and_summary(self):
        warned = entry('Hollow', 'done', files=['Hub/Proj/Hollow v2.f3d', 'Hub/Proj/Hollow v2.step'])
        warned['warnings'] = ['STEP has no bodies (Fusion showed 1)']
        self.manifest['entries'].append(warned)
        page, table = self.write()
        text = page.read_text(encoding='utf-8')
        self.assertIn('Warning: STEP has no bodies (Fusion showed 1)', text)
        self.assertIn('Exported, with a warning', text)
        self.assertLess(text.index('Hollow'), text.index('Good &lt;b&gt;'))
        rows = list(csv.DictReader(io.StringIO(table.read_text(encoding='utf-8-sig'))))
        self.assertEqual([r['warnings'] for r in rows if r['design'] == 'Hollow'],
                         ['STEP has no bodies (Fusion showed 1)'])
        rows = report.summary(self.run_info['counts'], self.run_info, self.manifest, '/out')['rows']
        self.assertIn(['Warnings', 1], rows)

    def test_thumbnail_shown_and_listed(self):
        self.manifest['entries'][0]['thumbnail'] = dict(path='Hub/Proj/Größen/Good _b_ v2.png')
        page, table = self.write()
        self.assertIn('<img class="thumb" src="Hub/Proj/Gr%C3%B6%C3%9Fen/Good%20_b_%20v2.png"',
                      page.read_text(encoding='utf-8'))
        rows = list(csv.DictReader(io.StringIO(table.read_text(encoding='utf-8-sig'))))
        self.assertEqual(rows[-1]['thumbnail'], 'Hub/Proj/Größen/Good _b_ v2.png')

    def test_other_files_have_their_own_table_and_count(self):
        pdf = entry('Spec', 'done', files=['Hub/Proj/Spec.pdf'])
        pdf['kind'] = 'file'
        drawing = entry('Drawing', 'skipped', 'Fusion cannot export this file type through its API (.f2d; '
                                              'fusion did not download it)')
        drawing['kind'] = 'file'
        self.manifest['entries'] += [pdf, drawing]
        self.run_info['counts'] = dict(exported=1, up_to_date=0, files=1, skipped=2, failed=2)
        page, table = self.write()
        text = page.read_text(encoding='utf-8')
        self.assertIn('<h2>Other files</h2>', text)
        self.assertLess(text.index('<h2>Designs</h2>'), text.index('<h2>Other files</h2>'))
        self.assertLess(text.index('<h2>Other files</h2>'), text.index('Spec'))
        self.assertIn('Other files saved: <b>1</b>', text)
        self.assertIn('href="Hub/Proj/Spec.pdf" aria-label="Spec: PDF">PDF</a>', text)
        # A file type Fusion cannot export, recorded as a skip by an older version, reads as not supported.
        self.assertIn('<td class="unsupported">Not supported</td>', text)
        self.assertIn('use File &gt; Export', text)
        self.assertIn('1 other file saved, 0 not saved; 1 file can&#x27;t be exported by an add-in '
                      '(electronics)', text)
        rows = list(csv.DictReader(io.StringIO(table.read_text(encoding='utf-8-sig'))))
        spec = next(r for r in rows if r['design'] == 'Spec')
        self.assertEqual((spec['kind'], spec['file'], spec['archive']), ('file', 'Hub/Proj/Spec.pdf', ''))
        self.assertEqual(next(r for r in rows if r['design'] == 'Bad')['kind'], 'design')
        rows = report.summary(self.run_info['counts'], self.run_info, self.manifest, '/out')['rows']
        self.assertEqual(rows, [['Exported now', 1], ['Other files saved', 1], ['Skipped', 2], ['Failed', 2]])
        statuses = {r['design']: r['status'] for r in rows_of(table)}
        self.assertEqual(statuses['Drawing'], 'unsupported')

    def test_unsupported_files_are_neutral_and_apart_from_failures_and_skips(self):
        boards = []
        for number in range(6):
            board = entry('Board %d' % number, 'unsupported',
                          'Fusion cannot export this file type through its API (.fbrd)')
            board['kind'] = 'file'
            boards.append(board)
        self.manifest = dict(entries=[entry('Good', 'done', files=['Hub/Proj/Good v2.f3d'])] + boards)
        self.run_info['discovery_errors'] = []
        counts = dict(exported=1, up_to_date=0, files=0, files_up_to_date=0, skipped=0, unsupported=6, failed=0)
        data = report.summary(counts, self.run_info, self.manifest, '/out')
        text = report.text_of(data)
        self.assertIn("6 files can't be exported by an add-in (electronics). They are not failures; "
                      "the report lists them.", text)
        self.assertNotIn('could not be saved', text)
        self.assertNotIn('Failed', text)
        self.assertNotIn('Skipped', text)
        page = report.render_html(self.manifest, self.run_info, counts)
        self.assertIn('Can\'t be exported by an add-in: <b>6</b>', page)
        self.assertIn('Failed: <b>0</b>', page)
        self.assertIn('0 other files saved, 0 not saved; 6 files can&#x27;t be exported by an add-in', page)
        statuses = [r['status'] for r in csv.DictReader(io.StringIO(report.render_csv(self.manifest, self.run_info)))]
        self.assertEqual(statuses, ['unsupported'] * 6 + ['done'])
        self.assertEqual(report.next_step('unsupported', ''), report.UNSUPPORTED_NEXT)

    def test_designs_only_skip_says_how_to_save_it(self):
        self.assertIn('Also save other files', report.next_step('skipped', 'Not a Fusion design: pdf'))
        self.assertIn('not a 3D design', report.next_step('skipped', 'No Fusion Design product (drawing)'))
        self.assertEqual(report.next_step('skipped', 'This drawing is open in Fusion with unsaved changes; save or '
                                                     'close it, then run again.'),
                         'Save or close it in Fusion, then export again.')

    def test_empty_folder_report(self):
        self.manifest = dict(entries=[])
        self.run_info['discovery_errors'] = []
        page, _ = self.write()
        self.assertIn('No items to list.', page.read_text(encoding='utf-8'))

    def test_resumed_slow_count_uses_the_folder(self):
        self.manifest['entries'][0]['slow_seconds'] = 90
        data = report.summary({}, dict(slow=0), self.manifest, '/out')
        self.assertTrue(any('1 item took Fusion over a minute' in n for n in data['notes']))

    def test_html_includes_summary_counts_and_notes_for_each_outcome(self):
        from html import escape
        warned = self.manifest['entries'][0]
        warned['references_unreadable'] = True
        for outcome in ({}, dict(canceled=True), dict(stopped_reason='Stopped safely.')):
            info = dict(self.run_info, **outcome)
            info.update(slow=1, moved=dict(versions=1, files=2),
                        tool_libraries=dict(exported=1, tools_exported=3))
            data = report.summary(info['counts'], info, self.manifest, '/out')
            page = report.render_html(self.manifest, info, info['counts'])
            for label, count in data['rows']:
                self.assertIn('%s: <b>%d</b>' % (escape(label), count), page)
            for note in data['notes']:
                self.assertIn(escape(note), page)
            self.assertIn(escape(data['headline']), page)

    def test_status_counts_link_and_account_warnings_once(self):
        from scripts import autorun
        warned = self.manifest['entries'][0]
        warned.update(references_unreadable=True, account_changed=True)
        self.manifest.update(schema=1, runs=[self.run_info])
        (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        self.assertTrue(any('Warnings: 1 item' in line for line in autorun.summary(self.root)))

    def test_open_path_per_platform(self):
        calls = []
        report.open_path('/x', platform='darwin', run=calls.append)
        report.open_path('C:/x', platform='win32', startfile=lambda p: calls.append(('start', p)))
        report.open_path('/y', platform='linux', run=calls.append)
        self.assertEqual(calls, [['open', '/x'], ('start', 'C:/x'), ['xdg-open', '/y']])


if __name__ == '__main__':
    unittest.main()


class LinkReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        broken = entry('Assembly', 'failed', 'A linked design is missing or cannot be opened (2 links).')
        broken.update(has_references=True, references=[dict(id='a'), dict(id='b')], fusion_error='5 : not resolved')
        stale = entry('Older', 'done', files=['Hub/Proj/Older v2.f3d', 'Hub/Proj/Older v2.step'])
        stale.update(has_references=True, references_out_of_date=True, references=[dict(id='c')])
        self.manifest = dict(entries=[broken, stale, entry('Plain', 'done', files=['Hub/Proj/Plain v2.f3d'])])
        self.run_info = dict(finished='t', cancelled=False, stopped_reason=None, discovery_errors=[])

    def test_summary_and_report_name_the_link_problem(self):
        counts = dict(exported=2, up_to_date=0, files=0, skipped=0, failed=1)
        text = report.summary_text(counts, self.run_info, self.manifest, '/out')
        self.assertIn('- Assembly: A linked design is missing or cannot be opened (2 links).', text)
        self.assertNotIn('not resolved', text)  # Fusion's own text is in the report, not the summary
        self.assertIn('1 design uses older versions of linked designs (a note, not a failure).', text)
        page = report.render_html(self.manifest, self.run_info, counts)
        self.assertIn('Fusion said: 5 : not resolved', page)
        self.assertIn('fix its links', page)
        self.assertIn('1 with out-of-date links (a note, not a failure)', page)
        self.assertIn('Note: Some of its links are out of date', page)
        rows = list(csv.DictReader(io.StringIO(report.render_csv(self.manifest, self.run_info))))
        by_name = {row['design']: row for row in rows}
        self.assertEqual((by_name['Assembly']['has_links'], by_name['Assembly']['links'],
                          by_name['Assembly']['fusion_error']), ('yes', '2', '5 : not resolved'))
        self.assertEqual(by_name['Older']['links_out_of_date'], 'yes')
        self.assertEqual((by_name['Plain']['has_links'], by_name['Plain']['links']), ('', ''))


class DrawingAndFormatOutputTests(unittest.TestCase):
    def setUp(self):
        drawing = entry('Sheet', 'done', files=['H/P/Sheet.dxf', 'H/P/Sheet.dwg', 'H/P/Sheet.pdf'])
        drawing.update(kind='drawing', files=[dict(path=p, sha256='x', bytes=1, role=p.rsplit('.', 1)[1])
                                              for p in ('H/P/Sheet.dxf', 'H/P/Sheet.dwg', 'H/P/Sheet.pdf')])
        crashed = entry('Closed', 'crashed', 'Fusion closed while exporting this drawing, so it is skipped.')
        crashed['kind'] = 'drawing'
        design = entry('Part', 'done')
        design['files'] = [dict(path=p, sha256='x', bytes=1, role=r) for p, r in (
            ('H/P/Part v2.f3d', 'archive'), ('H/P/Part v2.stl', 'stl'), ('H/P/Part v2.obj', 'obj'),
            ('H/P/Part v2.mtl', 'obj_material'))]
        design['format_errors'] = {'iges': "Your Fusion license doesn't include IGES export."}
        design['unavailable_formats'] = ['usd']
        self.manifest = dict(entries=[drawing, crashed, design])

    def rows(self):
        text = report.render_csv(self.manifest, {})
        return {r['design']: r for r in csv.DictReader(io.StringIO(text))}

    def test_csv_columns_are_appended(self):
        head = next(csv.reader(io.StringIO(report.render_csv(self.manifest, {}))))
        self.assertEqual(head[:26][-1], 'up_axis')
        self.assertEqual(head[26:], ['dxf', 'dwg', 'pdf', 'extra_formats', 'format_problems',
                                     'export_seconds', 'slowest_step'])

    def test_drawing_rows_have_kind_status_and_paths(self):
        rows = self.rows()
        self.assertEqual((rows['Sheet']['kind'], rows['Sheet']['status']), ('drawing', 'done'))
        self.assertEqual((rows['Sheet']['dxf'], rows['Sheet']['dwg'], rows['Sheet']['pdf']),
                         ('H/P/Sheet.dxf', 'H/P/Sheet.dwg', 'H/P/Sheet.pdf'))
        self.assertEqual((rows['Closed']['kind'], rows['Closed']['status']), ('drawing', 'crashed'))
        self.assertIn('Fusion closed', rows['Closed']['reason'])

    def test_design_rows_list_extra_files_and_format_problems(self):
        row = self.rows()['Part']
        self.assertEqual(row['extra_formats'], 'STL: H/P/Part v2.stl; OBJ: H/P/Part v2.obj; MTL: H/P/Part v2.mtl')
        self.assertEqual(row['format_problems'], "Not saved as IGES: Your Fusion license doesn't include IGES "
                                                 "export.; USD: this Fusion has no USD export")
        self.assertEqual(row['dxf'], '')

    def test_html_shows_the_crash_and_the_format_problem(self):
        page = report.render_html(self.manifest, {}, {})
        self.assertIn('Fusion closed', page)
        self.assertIn('Fusion closed while exporting this drawing', page)
        self.assertIn('retry-drawings', page)
        self.assertIn('Format problem: Not saved as IGES', page)
