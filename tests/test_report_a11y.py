"""Accessibility checks on the generated local report."""
from html.parser import HTMLParser
import re
import unittest

from tests.test_report_pictures import entry, render


class Tags(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.tags = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def all(self, tag):
        return [attrs for found, attrs in self.tags if found == tag]


def luminance(colour):
    if len(colour) == 4:
        colour = '#' + ''.join(c * 2 for c in colour[1:])
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
    return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))


class ReportAccessibilityTests(unittest.TestCase):
    def test_tables_and_headers(self):
        from fusion_bulk_export import report
        manifest = dict(entries=[entry('Example'), entry('Document', kind='file'),
                                 entry('Drawing', kind='drawing'), entry('Board', kind='electronics')],
                        tool_libraries=[dict(kind='tool_library', name='Library', status='done', path='tools.json')])
        page = Tags(report.render_html(manifest, {}, {}))
        tables = page.all('table')
        self.assertEqual(len(tables), 5)
        self.assertEqual({t['aria-label'] for t in tables},
                         {'Designs', 'Drawings', 'Other files', 'Tool libraries', 'Electronics'})
        self.assertTrue(page.all('th'))
        for header in page.all('th'):
            self.assertEqual(header.get('scope'), 'col')

    def test_named_native_toggle_and_focus(self):
        page = render(entry('Example'))
        tags = Tags(page)
        group = next(a for a in tags.all('div') if a.get('id') == 'views')
        self.assertEqual(group.get('role'), 'group')
        self.assertTrue(group.get('aria-label'))
        buttons = tags.all('button')
        self.assertEqual([a.get('type') for a in buttons], ['button', 'button'])
        self.assertEqual([a.get('aria-pressed') for a in buttons], ['true', 'false'])
        self.assertTrue(all('tabindex' not in a for a in buttons))
        self.assertRegex(page, r'\.views button:focus-visible\s*\{[^}]*outline: 2px solid var\(--link\);')
        self.assertIn('outline-offset: 2px;', page)

    def test_file_links_include_escaped_item_name_in_both_views(self):
        name = 'Example <part> & "copy"'
        tags = Tags(render(entry(name)))
        for extension, label in (('.f3d', 'F3D'), ('.step', 'STEP')):
            links = [a for a in tags.all('a') if a.get('href', '').endswith(extension)]
            self.assertEqual(len(links), 2)
            for link in links:
                self.assertEqual(link.get('aria-label'), name + ': ' + label)

    def test_wcag_aa_text_contrast_in_both_schemes(self):
        page = render(entry('Example'))
        style = re.search(r'<style>(.*?)</style>', page, re.S).group(1)
        schemes = re.findall(r':root\s*\{([^}]+)\}', style)
        self.assertEqual(len(schemes), 2)
        for scheme, declarations in zip(('light', 'dark'), schemes):
            tokens = dict(re.findall(r'--([a-z]+):\s*(#[0-9a-f]+)', declarations))
            for foreground in ('text', 'muted', 'bad', 'warn', 'good', 'link'):
                # The pressed toggle uses the line colour as its background.
                for background in (('bg', 'line') if foreground == 'text' else ('bg',)):
                    values = sorted((luminance(tokens[foreground]), luminance(tokens[background])))
                    ratio = (values[1] + .05) / (values[0] + .05)
                    with self.subTest(scheme=scheme, foreground=foreground, background=background):
                        self.assertGreaterEqual(ratio, 4.5)
