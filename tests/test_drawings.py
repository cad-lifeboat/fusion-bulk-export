from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import fusion, core


class DrawingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = NS(documents=fake.Documents())
        self.adapter = fusion.FusionAdapter(self.app)
        self.adapter.staging = core.Staging(self.root)
        self.file = fake.File(extension='f2d')
        self.file.drawing_delay = 3
        self.addCleanup(patch.stopall)
        patch.object(fusion.adsk, 'doEvents', fake.do_events).start()
        patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0).start()
        patch.object(fusion.time, 'sleep', lambda _: None).start()

    def test_waits_then_exports_all_formats_and_closes(self):
        paths = self.adapter.export_drawing(self.file, self.root / 'Drawing', ['dxf', 'dwg', 'pdf'])
        self.assertEqual({Path(p).suffix for p in paths}, {'.dxf', '.dwg', '.pdf', '.png'})
        self.assertTrue(all(fusion.drawing_complete(p) for p in paths if not str(p).endswith('.png')))
        self.assertEqual(self.app.documents.count, 0)

    def test_drawing_opens_shown_and_is_closed(self):
        self.adapter.export_drawing(self.file, self.root / 'Drawing', ['pdf'])
        self.assertIs(self.file.opened_visible, True)
        self.assertEqual(self.app.documents.count, 0)

    def test_timeout(self):
        self.file.drawing_delay = 1000
        with patch.object(fusion, 'DRAWING_OPEN_TIMEOUT', 0):
            with self.assertRaisesRegex(core.NotSaved, 'Timed out'):
                self.adapter.export_drawing(self.file, self.root / 'Drawing', ['pdf'])

    def test_cancel(self):
        with self.assertRaisesRegex(core.NotSaved, 'canceled'):
            self.adapter.export_drawing(self.file, self.root / 'Drawing', ['pdf'], lambda: True)
        self.assertEqual(self.app.documents.count, 0)

    def test_old_api_exports_pdf(self):
        self.file.old_drawing_api = True
        paths = self.adapter.export_drawing(self.file, self.root / 'Drawing', ['dxf', 'dwg', 'pdf'])
        self.assertEqual([Path(p).suffix for p in paths], ['.pdf', '.png'])
        self.assertEqual(self.adapter.details['unavailable_formats'], ['dxf', 'dwg'])

    def test_manifest_resume(self):
        data = fake.data([self.file])
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        counts = exporter.run(data)
        self.assertEqual(counts['drawings'], 1)
        entry = exporter.manifest['entries'][0]
        self.assertEqual(entry['kind'], 'drawing')
        self.assertEqual({f['role'] for f in entry['files']}, {'dxf', 'dwg', 'pdf', 'thumbnail'})
        self.assertEqual(exporter.run(data)['drawings_up_to_date'], 1)

    def test_added_format_keeps_existing_file(self):
        data = fake.data([self.file])
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        exporter.drawing_formats = ['pdf']
        exporter.run(data)
        pdf = next(f for f in exporter.manifest['entries'][0]['files'] if f['role'] == 'pdf')
        before = (self.root / pdf['path']).stat().st_mtime_ns
        exporter.drawing_formats = ['pdf', 'dxf']
        exporter.run(data)
        self.assertEqual((self.root / pdf['path']).stat().st_mtime_ns, before)
        self.assertIn('dxf', {f['role'] for f in exporter.manifest['entries'][0]['files']})

    def test_already_open_is_left_open(self):
        document = self.app.documents.open(self.file, True)  # opened by the person, shown
        self.adapter.export_drawing(self.file, self.root / 'Drawing', ['pdf'])
        self.assertIn(document, self.app.documents.items)
        self.assertEqual(document.closes, [])

    def test_crashed_record_is_skipped_until_retry(self):
        data = fake.data([self.file])
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        exporter.run(data)
        entry = exporter.manifest['entries'][0]
        entry.update(status='crashed', error='Fusion closed while exporting this drawing')
        exporter.record(entry)
        exporter.save()
        calls = self.file.calls
        exporter.run(data)
        self.assertEqual(self.file.calls, calls)
        self.assertEqual(entry['status'], 'crashed')
        exporter.retry_drawings = True
        exporter.run(data)
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'done')

    def test_stale_lock_replays_pending_drawing_and_retry_is_explicit(self):
        import json
        import os
        import socket
        import time
        data = fake.data([self.file])
        hub = data.dataHubs.item(0)
        project = hub.dataProjects.item(0)
        key = core.Exporter.item_key(hub, project, self.file)
        pending = dict(key=key, kind='drawing', id=self.file.id, version=3,
                       name=self.file.name, status='crashed', files=[],
                       error='Fusion closed while exporting this drawing')
        core.Journal(self.root / 'manifest.journal').append(pending)
        (self.root / 'export.lock').write_text(json.dumps(dict(
            pid=os.getpid() + 1, host=socket.gethostname(), started=time.time() - 60)))
        with patch('fusion_bulk_export.lock.process_alive', return_value=False):
            exporter = core.Exporter(self.root, self.adapter)
            exporter.drawings = True
            exporter.run(data)
        self.assertEqual(self.file.calls, 0)
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'crashed')
        exporter.retry_drawings = True
        exporter.run(data)
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'done')

    def test_report_csv_and_check_include_drawings(self):
        from fusion_bulk_export import report, checks
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        exporter.run(fake.data([self.file]))
        page, csv_path = report.write(exporter)
        html = Path(page).read_text(encoding='utf-8')
        self.assertIn('<h2>Drawings</h2>', html)
        self.assertIn('Drawing:', html)
        self.assertIn('DXF', html)
        self.assertIn('drawing', Path(csv_path).read_text(encoding='utf-8-sig'))
        self.assertIn('Exported 1 drawing (DXF, DWG, PDF).', report.summary_text(exporter.run_info['counts'], exporter.run_info, exporter.manifest, self.root))
        result = checks.check_folder(self.root)
        self.assertEqual(result['drawings'], 1)

    def test_fake_export_before_ready_is_a_crash(self):
        drawing = fake.Drawing(self.file)
        options = drawing.exportManager.createPDFExportOptions(str(self.root / 'early.pdf'))
        with self.assertRaises(fake.FusionCrashed):
            drawing.exportManager.execute(options)

    def test_partial_format_failure_keeps_successful_files_recorded(self):
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        data = fake.data([self.file])
        with patch.object(fake.DrawingManager, 'createDWGExportOptions', side_effect=RuntimeError('Export failed')):
            exporter.run(data)
        entry = exporter.manifest['entries'][0]
        self.assertEqual(entry['status'], 'failed')
        self.assertEqual([f['role'] for f in entry['files']], ['dxf'])
        exporter.run(data)
        self.assertEqual(exporter.manifest['entries'][0]['status'], 'done')


class DrawingSummaryTextTests(unittest.TestCase):
    def test_report_names_the_chosen_formats(self):
        from fusion_bulk_export import report
        counts = {'exported': 1, 'drawings': 2}
        for formats, text in ((None, '(DXF, DWG, PDF)'), (['dxf', 'pdf'], '(DXF, PDF)'), (['dxf'], '(DXF)')):
            info = {} if formats is None else {'drawing_formats': formats}
            data = report.summary_text(counts, info, {'entries': []}, '')
            self.assertIn('Exported 2 drawings %s.' % text, data)
            self.assertIn('Drawings exported %s' % text, data)

    def test_script_summary_line_names_the_chosen_formats(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('autorun_script', Path(__file__).resolve().parent.parent / 'scripts' / 'autorun.py')
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        counts = {'exported': 3, 'drawings': 1}
        self.assertTrue(script.count_line(counts).endswith('; Exported 1 drawing (DXF, DWG, PDF).'))
        self.assertTrue(script.count_line(counts, ['dxf']).endswith('; Exported 1 drawing (DXF).'))
        self.assertTrue(script.count_line({'exported': 3, 'drawings': 4}, ['dxf', 'pdf']).endswith('; Exported 4 drawings (DXF, PDF).'))
