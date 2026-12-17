"""Privacy sweep: every command that promises counts only keeps hub, project, folder and design
names out of stdout, stderr, and errors.log, on exports with failures, moves, renames, older
versions, links, and bundles. The names are distinctive markers with spaces, quotes, and unicode."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unicodedata
import unittest

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import errors  # noqa: E402
from scripts import autorun  # noqa: E402
from tests import test_autorun  # noqa: E402

FIRST = dict(hub='ZQX-hub \u00fcn\u00ef \u65e5\u672c', project='ZQX-proj caf\u00e9 \u00d1',
             folder="ZQX-folder O'Brien \u20ac", design='ZQX-design \u03a9 \u2603')
SECOND = dict(hub='ZQY-hub \u00e9t\u00e9', project='ZQY-proj \u0416 Name',
              folder='ZQY-folder \u00e5 two', design='ZQY-design \u00df three')
ALL = [value for names in (FIRST, SECOND) for value in names.values()]
# Parts of the names too, so a name cut in two (a width limit, a quote) is still found.
TOKENS = ['ZQX', 'ZQY']


def leaks(text):
    """The markers found in text, in any Unicode form and either case."""
    found = []
    for form in ('NFC', 'NFD'):
        flat = unicodedata.normalize(form, text).casefold()
        for marker in ALL + TOKENS:
            if unicodedata.normalize(form, marker).casefold() in flat:
                found.append(marker)
    return sorted(set(found))


class NoNamesSweepTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_autorun.AutorunTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.installed = Path(self.temp.name) / 'addin'
        self.installed.mkdir()
        self.seen = []  # every text the commands printed, with the command that did

    def build(self, names):
        """An account of marker names: an assembly with a link, a design whose export fails, a
        design that cannot be opened, a design that gets a new version, and a PDF."""
        self.asm = fake.File(names['design'] + ' assembly', 'asm', references=1, version=1)
        self.part = self.asm.childReferences.items[0]
        self.part.name = names['design'] + ' part'
        self.broken = fake.File(names['design'] + ' broken', 'broken')
        self.broken.failures = 99
        self.unopened = fake.File(names['design'] + ' unopened', 'unopened')
        self.unopened.open_error = 'Cannot open ' + names['design']
        self.versioned = fake.File(names['design'] + ' versioned', 'versioned', version=1)
        self.pdf = fake.File(names['design'] + '.pdf', 'pdf', extension='pdf')
        inner = fake.folder(names['folder'] + ' inner', files=[self.part, self.pdf])
        outer = fake.folder(names['folder'], files=[self.asm, self.versioned], folders=[inner])
        fixture = self.fixture
        fixture.data = fake.data([self.broken, self.unopened], [outer])
        hub = fixture.data.dataHubs.item(0)
        hub.name = names['hub']
        hub.dataProjects.item(0).name = names['project']
        fixture.app.data = fixture.data
        fixture.files = [self.asm, self.part, self.broken, self.unopened, self.versioned, self.pdf]

    def say(self, label, text):
        self.seen.append((label, text))
        self.assertEqual(leaks(text), [], label)

    def command(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = autorun.main(list(argv))
        self.say(' '.join(argv[:1] + argv[2:]), out.getvalue() + err.getvalue())
        return code

    def final_summary(self, label):
        """What the export or inventory command prints once the add-in has answered."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            autorun.wait(self.installed, self.fixture.output, 5, running=lambda: False)
        self.say(label, out.getvalue() + err.getvalue())

    def commands(self):
        output = str(self.fixture.output)
        self.command('status', output)
        self.command('status', output, '--json')
        self.command('check', output)
        self.command('check', output, '--strict')

    def test_sweep_across_failures_renames_moves_older_versions_links_and_bundles(self):
        self.build(FIRST)
        result = self.fixture.run_with(f3z_bundles=True)
        self.assertGreater(result['counts']['failed'], 0)
        self.assertEqual(result['counts']['exported'] > 0, True)
        self.final_summary('export 1')
        self.commands()
        # Rename everything, move a design, and give two designs new versions.
        self.build(SECOND)
        self.versioned.versionNumber = self.versioned.latestVersionNumber = 2
        self.asm.versionNumber = self.asm.latestVersionNumber = 2
        self.fixture.run_with(f3z_bundles=True)
        self.final_summary('export 2 (renames, newer versions)')
        self.commands()
        manifest = json.loads((self.fixture.output / 'manifest.json').read_text(encoding='utf-8'))
        statuses = {entry.get('status') for entry in manifest['entries']}
        self.assertIn('moved', statuses)  # the older versions went to Older versions
        self.assertTrue(any(entry.get('f3z') for entry in manifest['entries']))
        self.assertTrue(any(entry.get('references') for entry in manifest['entries']))
        # Run again after a failure was fixed, then with the older versions deleted.
        self.broken.failures = 0
        self.fixture.run_with(older_versions='delete')
        self.final_summary('export 3 (retry)')
        self.commands()
        self.fixture.run_with(mode='inventory')
        self.final_summary('inventory')
        self.commands()
        # Each command really printed something (a silent command would pass vacuously).
        self.assertTrue(all(text.strip() for _, text in self.seen), [l for l, t in self.seen if not t.strip()])
        self.assertGreaterEqual(len(self.seen), 20)

    def test_the_markers_are_found_when_names_are_asked_for(self):
        """A control: the sweep's detector sees the names where they are meant to be shown."""
        self.build(FIRST)
        self.fixture.run_with()
        self.assertEqual(leaks(''), [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            autorun.main(['check', str(self.fixture.output), '--names'])
        listing = (self.fixture.output / 'index.csv').read_text(encoding='utf-8')
        self.assertIn('ZQX', leaks(listing))

    def test_errors_log_keeps_names_out(self):
        name = FIRST['design']
        folder = FIRST['folder']
        causes = [
            OSError(2, 'No such file', '/Users/x/%s/%s/%s.f3d' % (FIRST['hub'], folder, name)),
            OSError(13, 'Denied', 'C:\\Users\\x\\%s\\%s.step' % (FIRST['hub'], name)),
            RuntimeError('3 : Could not open "%s" in "%s"' % (name, FIRST['project'])),
            RuntimeError("3 : Could not open '%s'" % name),
            RuntimeError('Cannot read /%s/%s/%s' % (FIRST['hub'], FIRST['project'], folder)),
            KeyError(name),
        ]
        for index, cause in enumerate(causes):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as log_dir:
                try:
                    try:
                        raise cause
                    except Exception as inner:
                        raise ValueError('wrapped') from inner
                except ValueError as error:
                    box = []
                    ui = type('UI', (), dict(inputBox=lambda s, *a: box.append(a),
                                              messageBox=lambda s, *a: box.append(a)))()
                    errors.show(ui, 'Bulk Export', error, log_dir)
                text = '\n'.join(str(part) for item in box for part in item)
                log = Path(log_dir, 'errors.log')
                if log.exists():
                    text += log.read_text(encoding='utf-8')
                self.assertEqual(leaks(text), [])


if __name__ == '__main__':
    unittest.main()
