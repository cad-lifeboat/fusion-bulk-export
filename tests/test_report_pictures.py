"""index.html's Pictures view: the toggle, the grouped grid of cards and what it links to."""
from html import escape
from html.parser import HTMLParser
import re
import unittest

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import report


def entry(name, status='done', path=(), hub='Hub', project='Proj', thumbnail=True, **more):
    stem = '/'.join([hub, project, *path, name])
    files = [dict(path=stem + ext, role=role) for ext, role in (('.f3d', 'archive'), ('.step', 'step'))]
    result = dict(hub=hub, project=project, path=list(path), name=name, version=3, status=status, error=None,
                  files=files if status == 'done' else [])
    if thumbnail:
        result['thumbnail'] = dict(path=stem + '.png')
    result.update(more)
    return result


def render(*entries, **run_info):
    return report.render_html(dict(entries=list(entries)), run_info, {})


class Page(HTMLParser):
    """The groups of the picture view: titles, and each card's tags and text."""

    def __init__(self, page):
        super().__init__()
        self.groups, self.cards, self.images, self.table_links = [], [], [], []
        self._stack = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('img', 'meta', 'br'):
            if tag == 'img':
                self.images.append(attrs)
                if self._inside('card'):
                    self.cards[-1]['images'].append(attrs)
            return
        kind = attrs.get('class') or ('table' if tag == 'table' else '')
        if tag == 'details' and kind == 'group':
            self.groups.append(dict(title='', cards=[], open='open' in attrs))
        if kind == 'card':
            self.cards.append(dict(text=[], links=[], images=[], title=None, classes=[]))
            self.groups[-1]['cards'].append(self.cards[-1])
        elif self._inside('card'):
            card = self.cards[-1]
            card['classes'].append(attrs.get('class'))
            if kind == 'name':
                card['title'] = attrs.get('title')
        if tag == 'a':
            if self._inside('card'):
                self.cards[-1]['links'].append([attrs['href'], '', attrs.get('class')])
            elif self._inside('table'):
                self.table_links.append([attrs['href'], ''])
        self._stack.append((tag, kind))

    def handle_endtag(self, tag):
        while self._stack and self._stack.pop()[0] != tag:
            pass

    def handle_data(self, data):
        if self._stack and self._stack[-1][0] == 'summary' and self._inside('group'):
            self.groups[-1]['title'] += data
        if self._inside('card'):
            self.cards[-1]['text'].append(data)
            if self._stack[-1][0] == 'a':
                self.cards[-1]['links'][-1][1] += data
        elif self._inside('table') and self._stack[-1][0] == 'a':
            self.table_links[-1][1] += data

    def _inside(self, kind):
        return any(found == kind for _, found in self._stack)


class PictureViewTests(unittest.TestCase):
    def test_toggle_and_grid_when_there_are_designs(self):
        page = render(entry('One'))
        self.assertRegex(page, r'<div class="views" id="views"[^>]* hidden>')  # shown by the script only
        self.assertIn('data-view="list" aria-pressed="true">List</button>', page)
        self.assertIn('data-view="pictures" aria-pressed="false">Pictures</button>', page)
        self.assertIn('<div id="list-view">', page)
        self.assertIn('<div id="picture-view" hidden>', page)
        self.assertLess(page.index('<h2>Designs</h2>'), page.index('id="views"'))
        self.assertLess(page.index('id="views"'), page.index('<table'))
        self.assertEqual(page.count('<h2>Designs</h2>'), 1)

    def test_absent_without_designs(self):
        other = entry('Spec', kind='file', thumbnail=False)
        for page in (render(), render(other), render(discovery_errors=[dict(path=['Hub'], error='No access')])):
            for text in ('id="views"', 'picture-view', 'class="card"', '<script'):
                self.assertNotIn(text, page)
            self.assertIn('<h2>Designs</h2>', page)

    def test_other_files_and_unreadable_folders_have_no_card(self):
        page = Page(render(entry('One'), entry('Spec', kind='file'),
                           discovery_errors=[dict(path=['Hub', 'Proj', 'Locked'], error='No access')]))
        self.assertEqual([card['title'] for card in page.cards], ['One v3'])

    def test_script_guards_storage_and_loads_nothing(self):
        page = render(entry('One'))
        script = re.search(r'<script id="view-script">(.*?)</script>', page, re.S).group(1)
        self.assertEqual(script.count('localStorage'), 2)
        self.assertEqual(len(re.findall(r'try \{[^}]*localStorage[^}]*\} catch', script)), 2)
        self.assertNotRegex(page, r'(?:src|href)="(?:[a-z]+:|//)')
        self.assertNotIn('@import', page)
        self.assertNotIn('url(', page)

    def test_groups_follow_hub_project_folder_in_export_order(self):
        # Recorded order is the export's; the list sorts by name and status instead. The last
        # entry stands for one a later run added to an earlier project.
        page = Page(render(
            entry('z root', hub='Zed', project='Beta'),
            entry('a deep', hub='Zed', project='Beta', path=['Parts', 'Small']),
            entry('m', hub='Zed', project='Alpha'),
            entry('b', 'failed', hub='Abc', project='Gamma', path=['F']),
            entry('c', hub='Zed', project='Beta', path=['Parts']),
            entry('a root', hub='Zed', project='Beta')))
        self.assertEqual([group['title'] for group in page.groups],
                         ['Zed / Beta', 'Zed / Beta / Parts', 'Zed / Beta / Parts / Small', 'Zed / Alpha',
                          'Abc / Gamma / F'])
        self.assertEqual([card['title'] for card in page.groups[0]['cards']], ['z root v3', 'a root v3'])
        self.assertTrue(all(group['open'] for group in page.groups))

    def test_thumbnail_and_placeholder_cards(self):
        html = render(entry('With', path=['Größen']), entry('Without', thumbnail=False))
        without, with_ = Page(html).cards  # the project's own designs come before its folders
        url = 'Hub/Proj/Gr%C3%B6%C3%9Fen/With.png'
        self.assertEqual(with_['links'][0], [url, '', 'pic'])
        self.assertEqual(with_['images'][0]['src'], url)
        self.assertEqual(without['images'], [])
        self.assertIn('<span class="pic">F3D</span>', html)
        self.assertEqual(with_['text'][0], 'With v3')

    def test_every_image_is_lazy_and_sized(self):
        images = Page(render(entry('One'), entry('Two'))).images
        self.assertEqual(len(images), 4)  # two in the list, two cards
        for image in images:
            self.assertEqual((image['loading'], image['decoding']), ('lazy', 'async'))
            self.assertEqual(image['width'], image['height'])
        self.assertEqual(sorted(image['width'] for image in images), ['160', '160', '64', '64'])

    def test_card_links_match_the_list(self):
        page = Page(render(entry('One'), entry('Two', path=['Sub'], thumbnail=False)))
        cards = [link[:2] for card in page.cards for link in card['links'] if link[2] != 'pic']
        self.assertEqual(sorted(cards), sorted(page.table_links))
        self.assertEqual([text for _, text in cards], ['F3D', 'STEP', 'F3D', 'STEP'])

    def test_f3z_is_linked_on_the_card(self):
        page = Page(render(entry('Assembly', thumbnail=False, f3z=dict(path='Hub/Proj/Assembly v3.f3z'))))
        self.assertIn(['Hub/Proj/Assembly%20v3.f3z', 'F3Z', None], page.cards[0]['links'])

    def test_status_mark_only_when_not_clean(self):
        page = Page(render(entry('Clean'), entry('Broke', 'failed'), entry('Left', 'skipped'),
                           entry('Board', 'unsupported'), entry('Thin', warnings=['STEP has no bodies'])))
        marks = {card['title']: [text for text in card['text']
                                 if text in ('Failed', 'Skipped', 'Not supported', 'Warning', 'Exported')]
                 for card in page.cards}
        self.assertEqual(marks, {'Clean v3': [], 'Broke v3': ['Failed'], 'Left v3': ['Skipped'],
                                 'Board v3': ['Not supported'], 'Thin v3': ['Warning']})

    def test_cards_carry_no_reason_or_next_step(self):
        page = Page(render(entry('Broke', 'failed', thumbnail=False, error='Synthetic export failure')))
        self.assertEqual(page.cards[0]['text'], ['F3D', 'Broke v3', 'Failed'])

    def test_names_are_escaped(self):
        name = '<b> & "double" \'single\''
        html = render(entry(name, hub=name, project=name, path=[name]))
        view = html[html.index('<div id="picture-view"'):html.index('<script')]
        self.assertNotIn('<b>', view)
        self.assertIn('title="%s v3">%s v3</div>' % (escape(name), escape(name)), view)
        self.assertIn('<summary>%s</summary>' % escape(' / '.join([name] * 3)), view)
        page = Page(html)
        self.assertEqual(page.cards[0]['title'], name + ' v3')
        self.assertEqual(page.groups[0]['title'], ' / '.join([name] * 3))

    def test_five_thousand_designs(self):
        entries = [entry('Design %04d' % n, project='Project %d' % (n % 20), path=['Folder %d' % (n % 7)])
                   for n in range(5000)]
        html = render(*entries)
        self.assertEqual(html.count('<div class="card">'), 5000)
        self.assertEqual(html.count('<img'), 10000)
        self.assertEqual(html.count('loading="lazy" decoding="async"'), 10000)
        self.assertIn('content-visibility: auto; contain-intrinsic-size:', html)


if __name__ == '__main__':
    unittest.main()
