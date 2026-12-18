"""Guard over every user-facing string of the add-in: no sentence explains which button does
what (buttons are named for what they do), and each dialog message stays short."""
import ast
import io
from pathlib import Path
import re
import tokenize
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'FusionBulkExport'
BUTTON_TALK = re.compile(r'\b(Yes|No|Cancel|OK)\b.*(open|opens|close|closes|stop|stops)', re.I)

# American spelling and usage in everything a user or contributor reads. A checkbox is "checked",
# not "ticked". A word glued to a quote, backtick or code punctuation is a name, not prose: the one
# British name left is `cancelled`, the older key of manifest.json runs and autorun-result.json and
# the job status value of 0.4.2 and earlier, still written or read for older readers and files.
BRITISH = re.compile(
    r'\b(cancell(ed|ing)|(un)?tick(s|ed|ing)?|grey(s|ed|ing)?|colours?|colour(ed|ing)'
    r'|behaviours?|queueing|(recogn|organ|real|summar|initial|normal|custom|optim|prioriti?|author|util)'
    r'is(e|es|ed|ing|ation|ations)|(model|label|travel|cancel|signal|level|total)l(ed|ing)'
    r'|judgement|honour(s|ed|ing)?|favour(s|ed|ite)?|centre(s|d)?|centred|towards|afterwards|whilst'
    r'|amongst|licence|catalogue|analys(e|es|ed|ing)|programmes?|learnt|spelt)\b', re.I)
GLUED_BEFORE, GLUED_AFTER = set('\'"`._-[/'), set('\'"`_-[(=')


def british(text):
    """The British spellings in a piece of prose, names glued to code punctuation left out."""
    found = []
    for match in BRITISH.finditer(text):
        word, start, end = match.group(0), match.start(), match.end()
        before = text[start - 1] if start else ''
        after = text[end] if end < len(text) else ''
        if (before and before in GLUED_BEFORE) or (after and after in GLUED_AFTER) or word.isupper():
            continue
        found.append(word)
    return found


def prose(path):
    """(line, text) of what a reader sees in a file: for Python, its string literals (docstrings
    included) and comments; for any other text file, every line."""
    source = path.read_text(encoding='utf-8')
    if path.suffix != '.py':
        yield from enumerate(source.splitlines(), 1)
        return
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != 'cancelled':
            yield node.lineno, node.value
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            yield token.start[0], token.string


def user_facing():
    top = ROOT.parent
    yield from sorted(top.glob('*.md'))
    yield from sorted(top.glob('changes/unreleased/*.md'))
    yield from sorted(path for path in top.glob('docs/*') if path.suffix in ('.md', '.json', '.svg', '.py'))
    yield from sorted(path for path in top.glob('packaging/*') if path.is_file())
    yield from sorted(top.glob('.github/**/*.yml'))
    yield from sorted(top.glob('scripts/*.py'))
    yield from sources()
    yield from sorted((ROOT / 'ui').glob('*.*'))


def literals(path):
    """(line, text) of every string literal in a Python file, docstrings left out (not shown)."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(getattr(first, 'value', None), ast.Constant):
                docstrings.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node.lineno, node.value


def sources():
    yield from sorted(ROOT.glob('*.py'))
    yield from sorted((ROOT / 'fusion_bulk_export').glob('*.py'))


class TextTests(unittest.TestCase):
    def test_documented_job_completion_message(self):
        from tests import fake_adsk as fake
        fake.install()
        from fusion_bulk_export.jobs import Service
        text = (ROOT.parent / 'docs' / 'job-protocol.md').read_text(encoding='utf-8')
        self.assertIn(Service.done_message({'exported': 38, 'up_to_date': 2},
                                          {'f3z': {'built': 3}}), text)

    def test_documented_empty_step_notes(self):
        from fusion_bulk_export.checks import no_solids_note
        readme = (ROOT.parent / 'README.md').read_text(encoding='utf-8')
        for surfaces, meshes in ((0, 0), (1, 0), (0, 1)):
            self.assertIn(no_solids_note(surfaces, meshes), readme)

    def test_documented_flags_exist_in_launcher(self):
        # Check spellings without importing the launcher or starting Fusion.
        source = (ROOT.parent / 'scripts' / 'autorun.py').read_text(encoding='utf-8')
        flags = {node.args[0].value for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == 'add_argument' and node.args
                 and isinstance(node.args[0], ast.Constant)}
        for name in ('AGENTS.md', 'README.md'):
            text = (ROOT.parent / name).read_text(encoding='utf-8')
            for flag in re.findall(r'`(--[a-z][a-z0-9-]*)', text):
                # install.py owns this flag.
                if flag != '--uninstall':
                    self.assertIn(flag, flags, name)

    def test_no_text_explains_buttons(self):
        found = []
        for path in sources():
            for line, text in literals(path):
                for part in text.splitlines():
                    if BUTTON_TALK.search(part):
                        found.append('%s:%d %s' % (path.name, line, part))
        for path in sorted((ROOT / 'ui').glob('*.*')):
            for number, part in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                for quoted in re.findall(r"'([^']*)'|>([^<]+)<", part):
                    text = ''.join(quoted)
                    if BUTTON_TALK.search(text):
                        found.append('%s:%d %s' % (path.name, number, text))
        self.assertEqual(found, [])

    def test_guard_catches_the_old_wording(self):
        self.assertTrue(BUTTON_TALK.search('Yes: open the report (index.html).  No: open the folder.'))
        self.assertTrue(BUTTON_TALK.search('OK tries again and carries on. Cancel stops the export'))
        self.assertFalse(BUTTON_TALK.search('Everything exported so far is kept. Try again now?'))

    def test_no_count_says_s_in_brackets(self):
        # "1 design(s)" reads badly: every count is written with words.plural().
        pattern = re.compile(r'\((e?s)\)')
        found = []
        scripts = sorted((ROOT.parent / 'scripts').glob('*.py'))
        for path in list(sources()) + scripts + [ROOT.parent / 'docs' / 'screens.py']:
            for line, text in literals(path):
                if pattern.search(text):
                    found.append('%s:%d %s' % (path.name, line, text))
        for path in sorted((ROOT / 'ui').glob('*.*')):
            for number, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                for quoted in re.findall(r"'([^']*)'|\"([^\"]*)\"|>([^<]+)<", text):
                    if pattern.search(''.join(quoted)):
                        found.append('%s:%d %s' % (path.name, number, ''.join(quoted)))
        self.assertEqual(found, [])

    def test_american_spelling(self):
        found = []
        for path in user_facing():
            for line, text in prose(path):
                for word in british(text):
                    found.append('%s:%d %s' % (path.relative_to(ROOT.parent), line, word))
        self.assertEqual(found, [])

    def test_cancelled_is_documented_only_as_the_old_name(self):
        # In the documentation, `cancelled` appears only where the line says it is what 0.4.2
        # and earlier wrote (the export's internal cancelled() check aside).
        found = []
        for path in user_facing():
            if path.suffix != '.md':
                continue
            for line, text in prose(path):
                if re.search(r'cancelled(?!\()', text, re.I) and '0.4.2' not in text:
                    found.append('%s:%d' % (path.relative_to(ROOT.parent), line))
        self.assertEqual(found, [])

    def test_spelling_guard_catches_british_words_and_spares_protocol_names(self):
        self.assertEqual(british('Cancelled after 3 items.'), ['Cancelled'])
        self.assertEqual(british('Tick its Run on Startup box; the colour stays grey.'), ['Tick', 'colour', 'grey'])
        self.assertEqual(british('Untick it, then recognise the behaviour.'), ['Untick', 'recognise', 'behaviour'])
        self.assertEqual(british('state `cancelled`, "cancelled": true, run_info[\'cancelled\'], .cancelled()'), [])
        self.assertEqual(british('var(--tick); EXIT_CANCELLED; progress.wasCancelled; TICK'), [])
        self.assertEqual(british('Canceled. Check its box; the color stays gray; checked toward the end.'), [])

    def test_plural(self):
        from fusion_bulk_export.words import form, plural
        self.assertEqual(plural(1, 'design'), '1 design')
        self.assertEqual(plural(8, 'design'), '8 designs')
        self.assertEqual(plural(0, 'design'), '0 designs')
        self.assertEqual(plural(2, 'entry'), '2 entries')
        self.assertEqual(plural(3, 'whole project'), '3 whole projects')
        self.assertEqual(plural(2, 'STEP file'), '2 STEP files')
        self.assertEqual(form(2, 'uses'), 'use')
        self.assertEqual(form(1, 'uses'), 'uses')
        self.assertEqual(form(2, 'it', 'them'), 'them')

    def test_retry_names_failed_items_and_handles_zero(self):
        from fusion_bulk_export import report
        for count, expected in ((0, ''), (1, 'Run again to retry 1 failed item.'),
                                (2, 'Run again to retry 2 failed items.')):
            with self.subTest(count=count):
                data = report.summary({'failed': count}, {}, {}, 'output')
                self.assertEqual(data['retry'], expected)

    def test_slow_note_does_not_promise_success_for_failed_items(self):
        from fusion_bulk_export import report
        page = ''.join(report.slow_html([dict(name='Example', project='', folder='',
                                             status='failed', slow_seconds=90)]))
        self.assertIn('Taking this long does not by itself mean the export failed.', page)
        self.assertNotIn('Nothing is wrong with the export', page)

    def test_empty_table_describes_its_own_list(self):
        from fusion_bulk_export import report
        page = ''.join(report.table_html([], 'Other files', 'File'))
        self.assertIn('No items to list.', page)
        self.assertNotIn('Nothing exported yet.', page)

    def test_dialog_messages_are_at_most_two_sentences_each(self):
        from tests import fake_adsk as fake
        fake.install()
        from fusion_bulk_export import command, errors, picker
        texts = [errors.no_hubs().message, errors.no_hubs().next_step, picker.OLD_FUSION,
                 picker.OTHER_FILES_WHY, command.trouble_text('The disk is full.', 'x')]
        texts += list(errors.NEXT_STEP.values())
        for text in texts:
            sentences = [s for s in re.split(r'(?<=[.?!])\s+', text.replace('\n', ' ')) if s.strip()]
            self.assertLessEqual(len(sentences), 3 if text.startswith('The export has paused') else 2, text)


# This is a grammar guard, not a general English parser. A short comma-delimited
# noun phrase followed by a conjunction is a list candidate. Clause markers and
# finite verbs distinguish ordinary two-part sentences from lists.
SERIAL = re.compile(r',\s+([^,.;:!?\n()]{1,70}?)\s+(and|or)\s+')
CLAUSE = re.compile(
    r'\b(any|either|and|or|but|so|when|while|which|who|that|if|since|because|although|'
    r'as|after|before|for|from|through|with|without|under|over|on|in|into|by|at|'
    r'then|than|never|only|every|each|it|they|you|we|your|their|this|those|'
    r'is|are|was|were|has|have|had|can|cannot|could|may|must|will|would|'
    r'does|do|did|means|opens|open|close|closes|quit|restart|click|check|'
    r'run|runs|read|write|waits|waited|keeps|keep|holds|shows|says|saves|'
    r'gets|goes|needs|takes|makes|made|starts|stops|stopped|looks|leaves|'
    r'renames|replaces|trims|guards|recall|set|save|export|fix|retry|claiming|'
    r'enabled|checking|naming|loaded|accepted|downloaded|modified|moved|removed|kept)\b', re.I)


# Candidates that are not lists of three or more, by file and the flagged words. Each needs a
# reason. A comma added here would be wrong (review of the serial-comma change, 2026-12-10).
SERIAL_ALLOWED = {
    ('README.md', ', scroll down and '): 'two steps after "open System Settings", not a list',
    ('README.txt', ', scroll down and '): 'two steps after "open System Settings", not a list',
    ('README.md', ', the tool-libraries box and '): 'one item: the box and its note',
    ('README.md', ', little commit and '): 'two kinds of memory after "on Windows", not a list',
    ('screens.py', ', the folder and '): 'one item: the folder and its note',
    ('f3z.py', ', one per distinct design and '): 'two keys: one per design and version',
    ('memory.py', ', "commit_total" and '): 'one pair of keys with one description',
    ('memory.py', ', its peak and '): 'one item: its peak and last value',
    ('picker.py', ', Move first and '): 'Move is first and the default: two predicates',
    ('upaxis.py', ', reason or '): 'a tuple of two: (axis, reason or None)',
}


def serial_candidates(text):
    text = re.sub(r'\s+', ' ', text)
    for match in SERIAL.finditer(text):
        middle = match[1]
        if len(middle.split()) <= 5 and not CLAUSE.search(middle):
            yield match


def serial_sources():
    for path in user_facing():
        # Published history is immutable. Only Unreleased notes are checked.
        if path.name == 'CHANGELOG.md':
            source = path.read_text(encoding='utf-8')
            active = False
            for number, line in enumerate(source.splitlines(), 1):
                if line.startswith('## '):
                    active = line == '## Unreleased'
                if active:
                    yield path, number, line
        else:
            for number, text in prose(path):
                yield path, number, text


# Recognizable private-data markers, not a detector for arbitrary personal names.
PRIVATE_FRAGMENT = re.compile(
    r'/(?:Users|home|var/home)/[^/\s]+|[A-Z]:[\\/]Users[\\/][^\\/\s]+'
    r'|urn:adsk:|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'
    r'|<(?:private|redacted)>|\[(?:private|redacted)\]', re.I)


class FragmentTests(unittest.TestCase):
    def test_unreleased_is_empty(self):
        text = (ROOT.parent / 'CHANGELOG.md').read_text(encoding='utf-8')
        section = text.split('## Unreleased', 1)[1].split('\n## ', 1)[0]
        if section.strip():
            self.fail('Add a changes/unreleased/<topic>.md fragment instead of CHANGELOG.md Unreleased notes.')

    def test_fragments_have_no_private_markers(self):
        for path in sorted(ROOT.parent.glob('changes/unreleased/*.md')):
            with self.subTest(fragment=path.name):
                # Do not echo potentially private contents on failure.
                self.assertFalse(bool(PRIVATE_FRAGMENT.search(path.read_text(encoding='utf-8'))),
                                 'Private marker in fragment')

    def test_private_marker_guard(self):
        for text in ('/Users/Example/file', '/home/example/file', '/var/home/example/file',
                     r'C:\Users\Example\file', 'urn:adsk:example', 'example@example.invalid',
                     '<private>', '[redacted]'):
            self.assertTrue(bool(PRIVATE_FRAGMENT.search(text)))
        self.assertFalse(bool(PRIVATE_FRAGMENT.search('- Save PDFs, designs, and uploads.')))

    def test_fragments_are_one_bullet_line(self):
        for path in sorted(ROOT.parent.glob('changes/unreleased/*.md')):
            with self.subTest(fragment=path.name):
                lines = path.read_text(encoding='utf-8').splitlines()
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].startswith('- '))
                self.assertTrue(lines[0][2:].strip())


class SerialCommaTests(unittest.TestCase):
    def test_shipped_text(self):
        hits = ['%s:%d: %s' % (p.relative_to(ROOT.parent), n, m[0])
                for p, n, text in serial_sources() for m in serial_candidates(text)
                if (p.name, m[0]) not in SERIAL_ALLOWED]
        self.assertEqual(hits, [], '\n'.join(hits))

    def test_allowlist_is_still_needed(self):
        found = {(p.name, m[0]) for p, _, text in serial_sources() for m in serial_candidates(text)}
        self.assertEqual(sorted(set(SERIAL_ALLOWED) - found), [])

    def test_candidates(self):
        for text in ('a, b and c', 'a, b or c', 'hubs, projects and folders',
                     'PDFs, uploaded images or other files'):
            self.assertTrue(list(serial_candidates(text)), text)
        for text in ('a and b', 'a, b, and c', 'a, b, or c',
                     'When ready, open Fusion and sign in.'):
            self.assertFalse(list(serial_candidates(text)), text)

    def test_no_ad_hoc_english_joins(self):
        found = []
        for path in list(sources()) + list((ROOT.parent / 'scripts').glob('*.py')):
            if path.name == 'words.py':
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == 'join' and isinstance(node.func.value, ast.Constant)
                        and node.func.value.value in (', ', ' and ', ' or ', ', and ', ', or ')):
                    found.append('%s:%d' % (path.name, node.lineno))
        self.assertEqual(found, [])

    def test_join_list(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from fusion_bulk_export.words import join_list
        self.assertEqual(join_list([]), '')
        self.assertEqual(join_list(['a']), 'a')
        self.assertEqual(join_list(['a', 'b']), 'a and b')
        self.assertEqual(join_list(iter(['a', 'b', 'c'])), 'a, b, and c')
        self.assertEqual(join_list(['a', 'b', 'c'], 'or'), 'a, b, or c')


if __name__ == '__main__':
    unittest.main()
