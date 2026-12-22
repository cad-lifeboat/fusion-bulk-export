"""On Windows no file gets a path Explorer cannot open, copy, or unzip."""
import json
import os
from pathlib import Path, PureWindowsPath
import tempfile
import unittest
import zipfile
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import names, report
from fusion_bulk_export.checks import file_sha256
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter

ROOT = PureWindowsPath('C:\\FusionExport')


def chain(*parts):
    return [(name, 'id:%d:%s' % (index, name)) for index, name in enumerate(parts)]


def length(root, segments, base, ending):
    return names.windows_length(root) + 1 + len('/'.join([name for name, _ in segments] + [base])) + ending


class CompactTests(unittest.TestCase):
    def test_a_path_that_fits_is_left_alone(self):
        segments = chain('Hub', 'Project', 'Folder', 'Inner')
        self.assertEqual(names.compact(segments, 'Part', 10, ROOT, 2), (segments, 'Part'))

    def test_deep_folders_become_the_last_one_with_a_tag(self):
        segments = chain('Hub', 'Project', *['Level %d of a deep folder' % n for n in range(8)])
        short, base = names.compact(segments, 'Deep part', 10, ROOT, 2)
        self.assertEqual([name for name, _ in short[:2]], ['Hub', 'Project'])
        self.assertRegex(short[2][0], '^Level 7 of a deep folder~[0-9a-f]{4}$')
        self.assertEqual((len(short), base), (3, 'Deep part'))

    def test_every_length_fits_with_room_to_move_and_unzip(self):
        for root_length in (3, 15, 60, 100, 140):
            root = PureWindowsPath('C:\\' + 'r' * (root_length - 3))
            for size in (1, 10, 40, 64):
                for depth in range(0, 12):
                    segments = chain('h' * size, 'p' * size, *['%d' % n + 'f' * (size - 1) for n in range(depth)])
                    short, base = names.compact(segments, 'b' * size, 10, root, 2)
                    with self.subTest(root=root_length, size=size, depth=depth):
                        full = length(root, short, base, 10)
                        self.assertLessEqual(full + names.WINDOWS_MOVE_ROOM, names.WINDOWS_LIMIT)
                        self.assertLessEqual(full - names.windows_length(root) - 1, names.WINDOWS_RELATIVE_LIMIT)

    def test_nothing_short_enough_keeps_the_real_names(self):
        segments = chain('h' * 64, 'p' * 64, 'f' * 64)
        root = PureWindowsPath('C:\\' + 'r' * 197)  # the longest output folder allowed
        self.assertEqual(names.compact(segments, 'b' * 64, 10, root, 2), (segments, 'b' * 64))
        short, _ = names.compact(chain('Hub', 'Project', 'f' * 64), 'b' * 64, 10, root, 2)
        self.assertEqual(len(short), 3)

    def test_emoji_count_as_windows_counts_them(self):
        segments = chain('h', 'p', *['\U0001f680' * 32 + str(n) for n in range(4)])
        short, base = names.compact(segments, '\U0001f680' * 60, 10, ROOT, 2)
        text = '/'.join([name for name, _ in short] + [base])
        self.assertLessEqual(names.windows_length(text) + 10, names.WINDOWS_RELATIVE_LIMIT)

    def test_a_cut_name_never_becomes_a_device_name(self):
        segments = chain('CON' + 'x' * 60, 'p' * 64, *['f' * 64] * 4)
        for name, _ in names.compact(segments, 'b' * 64, 10, ROOT, 2)[0]:
            self.assertEqual(names.clean(name), name)


class ExportTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'an export folder of an ordinary length, as people have'
        self.root = self.root.with_name(self.root.name[:max(70 - len(temporary.name), 1)])

    def export(self, data, platform='win32', **options):
        exporter = Exporter(self.root, FusionAdapter(NS(documents=fake.Documents())))
        exporter.platform = platform
        exporter.run(data, **options)
        self.manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        self.entries = {entry['id']: entry for entry in self.manifest['entries'] if entry['status'] == 'done'}
        self.counts = exporter.run_info['counts']
        return exporter

    @staticmethod
    def deep(files, last='Brackets', levels=6):
        folders = [fake.folder(last, files=files)]
        for number in range(levels):
            folders = [fake.folder('Level %d of a rather deep folder' % number, folders=folders)]
        return folders

    def paths(self, identity):
        return [info['path'] for info in self.entries[identity]['files']]

    def assert_short(self):
        for path in self.root.rglob('*'):
            self.assertLessEqual(len(str(path)), names.WINDOWS_LIMIT, path)

    def test_one_folder_stays_together_and_a_repeat_run_exports_nothing(self):
        data = lambda: fake.data([fake.File('Short', 'short')],
                                 self.deep([fake.File('One', 'one'), fake.File('Two', 'two')]))
        self.export(data())
        self.assert_short()
        self.assertEqual(self.paths('one')[0].rsplit('/', 1)[0], self.paths('two')[0].rsplit('/', 1)[0])
        self.assertRegex(self.paths('one')[0].split('/')[2], '^Brackets~[0-9a-f]{4}$')
        self.assertEqual(len(self.entries['one']['path']), 7)
        self.assertEqual(self.paths('short')[0].count('/'), 2)
        before = {identity: self.paths(identity) for identity in self.entries}
        self.export(data())
        self.assertEqual((self.counts['exported'], self.counts['up_to_date']), (0, 3))
        self.assertEqual({identity: self.paths(identity) for identity in self.entries}, before)

    def test_two_deep_folders_of_one_name_stay_apart(self):
        folders = (self.deep([fake.File('Part', 'a')], levels=6)
                   + [fake.folder('Other', folders=self.deep([fake.File('Part', 'b')], levels=6))])
        self.export(fake.data([], folders))
        self.assertNotEqual(self.paths('a')[0], self.paths('b')[0])
        self.assertTrue(all((self.root / path).is_file() for path in self.paths('a') + self.paths('b')))

    def test_a_new_version_and_the_older_one_both_stay_short(self):
        self.export(fake.data([], self.deep([fake.File('Part ' + 'x' * 50, 'a', version=9)])))
        folder = self.paths('a')[0].rsplit('/', 1)[0]
        self.export(fake.data([], self.deep([fake.File('Part ' + 'x' * 50, 'a', version=10)])))
        self.assert_short()
        self.assertEqual(self.paths('a')[0].rsplit('/', 1)[0], folder)
        self.assertTrue(list((self.root / 'Older versions').rglob('*v9.f3d')))

    def test_a_long_path_of_an_earlier_version_is_moved_once(self):
        data = lambda: fake.data([], self.deep([fake.File('Part', 'a')]))
        self.export(data(), platform='linux')  # as before: every folder
        self.assertEqual(self.paths('a')[0].count('/'), 9)
        path = self.root / 'manifest.json'
        self.manifest['entries'][0]['long_path'] = True
        path.write_text(json.dumps(self.manifest), encoding='utf-8')
        self.export(data())
        self.assertEqual((self.counts['exported'], self.counts.get('moved')), (0, 1))
        self.assertEqual(self.paths('a')[0].count('/'), 3)
        self.assertTrue(all((self.root / name).is_file() for name in self.paths('a')))
        self.assertNotIn('long_path', self.entries['a'])
        self.export(data())
        self.assertFalse(self.counts.get('moved'))

    def two_long(self):
        """Two designs of one name in two folders of one name, saved with every folder, as an earlier
        version did. Returns (the account, {id: {role: SHA-256}})."""
        data = lambda: fake.data([], self.deep([fake.File('Part', 'a')])
                                 + [fake.folder('Other', folders=self.deep([fake.File('Part', 'b')]))])
        self.export(data(), platform='linux')
        for entry in self.manifest['entries']:
            entry['long_path'] = True
            for info in entry['files']:  # the fake writes the same bytes for both: make them differ
                path = self.root / info['path']
                if info['role'] == 'archive':
                    with zipfile.ZipFile(path, 'a') as archive:
                        archive.writestr('design-' + entry['id'], entry['id'])
                stat = path.stat()
                info.update(sha256=file_sha256(path), bytes=stat.st_size, mtime_ns=stat.st_mtime_ns,
                            ctime_ns=stat.st_ctime_ns, inode=stat.st_ino)
        (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        sums = {identity: self.sums(identity) for identity in 'ab'}
        self.assertNotEqual(sums['a']['archive'], sums['b']['archive'])
        return data, sums

    def sums(self, identity):
        return {info['role']: file_sha256(self.root / info['path']) for info in self.entries[identity]['files']}

    def one_tag(self):
        """Every folder gets the same four-character tag: two short names are then the same."""
        real = names.tag
        return patch.object(names, 'tag', lambda identity, length=4: ('aaaa' + real(identity, 64)[4:])[:length])

    def test_moving_two_designs_to_the_same_short_name_loses_neither(self):
        data, before = self.two_long()
        with self.one_tag():
            self.export(data())
            self.assertEqual((self.counts['exported'], self.counts['failed'], self.counts['moved']), (0, 0, 2))
            self.assertEqual(len({name.casefold() for name in self.paths('a') + self.paths('b')}),
                             len(self.paths('a')) + len(self.paths('b')))
            self.assertEqual({identity: self.sums(identity) for identity in 'ab'}, before)
            placed = {identity: self.paths(identity) for identity in 'ab'}
            self.export(data())
        self.assertFalse(self.counts.get('moved'))
        self.assertEqual((self.counts['exported'], self.counts['up_to_date']), (0, 2))
        self.assertEqual({identity: self.paths(identity) for identity in 'ab'}, placed)
        self.assert_short()

    def test_a_file_of_the_persons_own_at_the_short_name_is_never_replaced(self):
        data, before = self.two_long()
        with self.one_tag():
            hub, project = self.paths('a')[0].split('/')[:2]
            mine = self.root / hub / project / 'Brackets~aaaa' / 'Part v3.f3d'
            mine.parent.mkdir(parents=True)
            mine.write_bytes(b'mine')
            self.export(data())
        self.assertEqual(mine.read_bytes(), b'mine')
        self.assertEqual((self.counts['exported'], self.counts['failed'], self.counts['moved']), (0, 0, 2))
        self.assertEqual({identity: self.sums(identity) for identity in 'ab'}, before)

    def test_a_file_in_use_during_the_move_is_moved_by_the_next_export(self):
        for allowed in range(5):
            with self.subTest(allowed=allowed):
                self.setUp()
                data, before = self.two_long()
                calls = []
                real = Exporter.retry_move

                def busy(function, *args, **kwargs):
                    calls.append(function)
                    if len(calls) > allowed:
                        raise PermissionError('in use')
                    return real(function, *args, **kwargs)
                with patch.object(Exporter, 'retry_move', staticmethod(busy)):
                    self.export(data())
                self.assertGreater(self.counts['failed'], 0)
                self.export(data())
                self.assertEqual((self.counts['exported'], self.counts['failed']), (0, 0))
                self.assertEqual({identity: self.sums(identity) for identity in 'ab'}, before)
                self.assert_short()

    def test_folders_left_empty_are_removed_and_others_are_kept(self):
        data, _ = self.two_long()
        hub, project = self.paths('a')[0].split('/')[:2]
        folder = (self.root / self.paths('b')[0]).parent
        note = folder.parent / 'my note.txt'
        with open(names.long_path(note), 'w') as stream:
            stream.write('mine')
        old = (self.root / self.paths('a')[0]).parents
        self.export(data())
        self.assertEqual(self.counts['moved'], 2)
        self.assertFalse(os.path.lexists(names.long_path(folder)))  # empty: gone
        with open(names.long_path(note)) as stream:                 # its parent holds a file: kept
            self.assertEqual(stream.read(), 'mine')
        self.assertFalse(os.path.lexists(names.long_path(old[0])))
        self.assertTrue((self.root / hub / project).is_dir())

    def test_a_new_version_of_a_long_design_moves_the_old_one_to_a_short_path(self):
        for choice in ('move', 'delete'):
            with self.subTest(choice=choice):
                self.setUp()
                account = lambda version: fake.data([], self.deep([fake.File('Part', 'a', version=version)], levels=7))
                self.export(account(3), platform='linux')
                old = self.sums('a')
                self.manifest['entries'][0]['long_path'] = True
                (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
                self.export(account(4), older_versions=choice)
                self.assertEqual((self.counts['exported'], self.counts['failed']), (1, 0))
                self.assert_short()  # no long folder is left either
                moved = [info for entry in self.manifest['entries'] for info in entry.get('moved_files', [])]
                self.assertEqual(len(moved), 3 if choice == 'move' else 0)
                for info in moved:
                    self.assertRegex(info['moved_to'], '^Older versions/Hub/Project/Brackets~[0-9a-f]{4}/Part v3')
                    self.assertEqual(file_sha256(self.root / info['moved_to']), info['sha256'])
                    if info['role'] in old:
                        self.assertEqual(info['sha256'], old[info['role']])

    def test_a_renamed_design_stays_short(self):
        self.export(fake.data([], self.deep([fake.File('Part', 'a')])))
        self.export(fake.data([], self.deep([fake.File('n' * 100, 'a')])))
        self.assert_short()
        self.assertEqual(self.entries['a']['name'], 'n' * 100)
        self.assertTrue(self.paths('a')[0].rsplit('/', 1)[1].startswith('nnn'))

    def test_the_report_names_the_full_folder(self):
        exporter = self.export(fake.data([], self.deep([fake.File('Part', 'a')])))
        page = report.render_html(self.manifest, exporter.run_info, None)
        for number in range(6):
            self.assertIn('Level %d of a rather deep folder' % number, page)


if __name__ == '__main__':
    unittest.main()
