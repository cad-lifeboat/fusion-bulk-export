"""docs/screens.py draws the README's dialog and report illustrations: the words in them are the add-in's."""
from html import unescape
import importlib.util
from pathlib import Path
import re
import unittest

from tests import fake_adsk as fake

fake.install()

from fusion_bulk_export import command, picker, report, results  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('screens', ROOT / 'docs' / 'screens.py')
screens = importlib.util.module_from_spec(spec)
spec.loader.exec_module(screens)


class ScreensTests(unittest.TestCase):
    def test_dialog_words_match_the_add_in(self):
        self.assertEqual(screens.OTHER_FILES, picker.OTHER_FILES)
        self.assertEqual(screens.STEP, picker.STEP)
        self.assertEqual(screens.TOOL_LIBRARIES, picker.TOOL_LIBRARIES)
        self.assertEqual(screens.TOOL_LIBRARIES_NOTE, picker.TOOL_LIBRARIES_NOTE)
        self.assertEqual(screens.F3Z, picker.F3Z)
        self.assertEqual(screens.F3Z_NOTE, picker.F3Z_NOTE)
        self.assertEqual(screens.OLDER, picker.OLDER)
        self.assertEqual(('move', screens.OLDER_CHOICE), picker.OLDER_CHOICES[0])  # the default, first
        self.assertEqual(screens.RECENT_FIRST, picker.RECENT_FIRST)
        self.assertEqual(screens.VERSIONS, picker.VERSIONS)
        self.assertEqual((0, screens.VERSIONS_CHOICE), picker.VERSIONS_CHOICES[0])  # the default, first
        self.assertEqual(screens.DRAWINGS, 'Drawings (DXF, DWG, and PDF)')
        self.assertEqual(screens.CHOOSE, picker.CHOOSE)
        self.assertTrue(screens.VERSION.startswith('Fusion Bulk Export '))
        page = (ROOT / 'FusionBulkExport' / 'ui' / 'tree.html').read_text(encoding='utf-8')
        hint = re.search(r'<div class="hint">(.*?)</div>', page, re.S).group(1)
        self.assertEqual(screens.TREE_HINT, " ".join(re.sub(r"<[^>]+>", "", hint).split()))
        self.assertIn('placeholder="%s"' % screens.FILTER, page)
        self.assertEqual(screens.RESULTS_TITLE, results.TITLE)
        self.assertEqual(screens.CLOSE, results.CLOSE)
        self.assertEqual(screens.PAGE_BUTTONS, tuple(label for _, label in results.BUTTONS))
        self.assertEqual(screens.SAVED_IN, results.SAVED_IN)

    def test_progress_text_is_what_the_add_in_writes(self):
        self.assertEqual(command.describe(screens.PROGRESS_STATE).replace('%%', '%'), screens.PROGRESS_TEXT)

    def test_report_words_are_what_the_report_writes(self):
        page = report.render_html(screens.report_manifest(), dict(finished=screens.REPORT_FINISHED),
                                  screens.REPORT_COUNTS)
        self.assertIn('<h1>%s</h1>' % screens.REPORT_TITLE, page)
        self.assertIn('<h2>%s</h2>' % screens.REPORT_HEADING, page)
        self.assertEqual(tuple(re.findall(r'<th scope="col">(.*?)</th>', page)), screens.REPORT_COLUMNS)
        counts = [(label, screens.REPORT_COUNTS.get(key, 0)) for label, key in screens.REPORT_COUNT_LABELS]
        self.assertEqual([(unescape(label), int(value)) for label, value in
                          re.findall(r'<span>([^<]*?): <b>(\d+)</b></span>', page)], counts)
        self.assertIn('>%s</div>' % screens.REPORT_TOTALS, page)
        self.assertIn(screens.REPORT_LAST_RUN % screens.REPORT_FINISHED, unescape(page))
        self.assertEqual(page.count('<img class="thumb"'),
                         sum(1 for design in screens.REPORT_DESIGNS if design[-1]))
        # Every line drawn is on the page (the window's title is the file's name).
        words = ' '.join(unescape(re.sub(r'<[^>]+>', ' ', page)).split())
        drawn = [unescape(value) for value in re.findall(r'<text [^>]*>([^<]*)</text>', screens.report_svg())]
        labels = ['%s: %d' % count for count in counts]
        for value in drawn:
            if value != screens.REPORT_FILE and value not in labels:
                self.assertIn(value, words)
        for value in labels + [screens.REPORT_TITLE, screens.REPORT_HEADING] + list(screens.REPORT_COLUMNS):
            self.assertIn(value, drawn)

    def test_drawings_render_and_name_nothing_real(self):
        for draw in screens.SCREENS.values():
            svg = draw()
            self.assertTrue(svg.startswith('<svg'))
            self.assertIn('Fusion Bulk Export', svg)
            self.assertNotIn('drawings as PDF', svg)
        data = screens.summary_data()
        self.assertEqual(data['retry'], 'Run again to retry 1 failed item.')
        self.assertIn(data['headline'], screens.progress_svg())
        for label in screens.PAGE_BUTTONS + (screens.CLOSE,):
            self.assertIn('>%s</text>' % label, screens.progress_svg())
        self.assertNotIn('>Yes</text>', screens.progress_svg())


if __name__ == '__main__':
    unittest.main()
