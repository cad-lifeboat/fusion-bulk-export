"""Portable names and deterministic path allocation, without Fusion."""
import random
import re
import unicodedata
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import fake_adsk as fake
from fusion_bulk_export import names
from fusion_bulk_export.core import Exporter


class NamesTests(unittest.TestCase):
    def test_windows_device_spellings_and_extensions(self):
        devices = ['CON', 'PRN', 'AUX', 'NUL']
        devices += [prefix + str(i) for prefix in ('COM', 'LPT') for i in range(1, 10)]
        allocator = names.Names()
        paths = set()
        for index, value in enumerate(name + suffix for device in devices
                                      for name in (device, device.lower(), device.title())
                                      for suffix in ('', '.txt', '.tar.gz')):
            with self.subTest(index=index):
                cleaned = names.clean(value)
                self.assertTrue(cleaned.startswith('_'))
                result = allocator.claim('folder', cleaned, 'item:%d' % index)
                self.assertNotIn(names.fold(result), paths)
                paths.add(names.fold(result))

    def test_shortening_cannot_create_a_device_name(self):
        for device in ('CON', 'PRN', 'AUX', 'NUL', 'COM1', 'LPT9'):
            with self.subTest(device=device):
                result = names.clean(device + 'sole', len(device))
                self.assertNotIn(result.upper(), names.RESERVED)
                self.assertLessEqual(len(result), len(device))

    def test_dot_only_and_255_character_components_resume(self):
        values = ['.', '..', '...', ' . . ', 'part.', 'part ', 'PART',
                  'x' * 255, 'x' * 254 + 'y', '😀' * 255, 'é' * 255,
                  'Café', 'Cafe\u0301']
        for suffixes in ([''], ['.pdf'], names.design_suffixes(3)):
            allocator = names.Names()
            paths = set()
            allocations = []
            for index, value in enumerate(values):
                base = names.clean(value)
                identity = 'item:%d' % index
                allocated = allocator.claim_group('folder', base, suffixes, identity)
                allocations.append((base, identity, allocated))
                for suffix in suffixes:
                    full = allocated + suffix
                    self.assertTrue(full)
                    self.assertEqual(full, full.rstrip(' .'))
                    self.assertLessEqual(len(full.encode('utf-8')), 255)
                    self.assertLessEqual(names.windows_length(full), 255)
                    self.assertNotIn(names.fold(full), paths)
                    paths.add(names.fold(full))
            for base, identity, allocated in reversed(allocations):
                self.assertEqual(allocator.claim_group('folder', base, suffixes, identity), allocated)

    def test_superscript_device_names(self):
        for prefix in ('COM', 'LPT'):
            for digit in '¹²³':
                for suffix in ('', '.txt'):
                    with self.subTest(prefix=prefix, digit=digit, suffix=suffix):
                        self.assertTrue(names.clean(prefix + digit + suffix).startswith('_'))

    def test_disk_aliases_are_not_available_to_another_item(self):
        for existing in ('PART v3.f3d', 'Cafe\u0301 v3.f3d'):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as root:
                exporter = Exporter(Path(root), None)
                directory = Path(root) / 'Hub' / 'Project'
                directory.mkdir(parents=True)
                original = directory / existing
                original.write_bytes(b'earlier item')
                file = fake.File('part' if existing.startswith('PART') else 'Café', 'new')
                from fusion_bulk_export.core import walk
                hub, project, folders, file = next(iter(walk(fake.data([file]))))
                stem, _ = exporter.destination(hub, project, folders, file)
                self.assertNotEqual(names.fold(stem.name + '.f3d'), names.fold(existing))
                self.assertEqual(original.read_bytes(), b'earlier item')

    def test_decomposed_disk_names_keep_recorded_ownership(self):
        for value in ('Café', 'Ångström', '한글', 'q\u0307'):
            allocator = names.Names()
            first = allocator.claim('', value, 'first')
            second = allocator.claim('', unicodedata.normalize('NFD', value), 'second')
            self.assertNotEqual(names.fold(first), names.fold(second))
            for ownership in ('held', 'owned'):
                with self.subTest(value=value, ownership=ownership), tempfile.TemporaryDirectory() as root:
                    exporter = Exporter(Path(root), None)
                    name = value + ' v3.f3d'
                    relative = 'Hub/Project/' + name
                    owned = [relative] if ownership == 'owned' else ()
                    if ownership == 'held':
                        exporter.hold(dict(id='same'), [relative])
                    with patch('fusion_bulk_export.core.os.listdir',
                               return_value=[unicodedata.normalize('NFD', name)]):
                        self.assertTrue(exporter.free('Hub/Project', name, 'same', owned))
                        self.assertFalse(exporter.free('Hub/Project', name, 'different'))

    def test_windows_case_only_names_collide(self):
        with tempfile.TemporaryDirectory() as root:
            exporter = Exporter(Path(root), None)
            exporter.platform = 'win32'
            with patch('fusion_bulk_export.core.os.listdir', return_value=['Part v3.f3d']):
                self.assertFalse(exporter.free('Hub/Project', 'part v3.f3d', 'different'))
            allocator = names.Names()
            first = allocator.claim_group('', 'Part', names.design_suffixes(3), 'first')
            second = allocator.claim_group('', 'part', names.design_suffixes(3), 'second')
            self.assertNotEqual(names.fold(first), names.fold(second))

    def test_leading_dots_are_visible(self):
        self.assertEqual(names.clean('.part'), '_part')

    def test_reserved_names_and_trailing_characters(self):
        for name in names.RESERVED:
            for suffix in ('', '.txt', '.more.txt', ' .txt'):
                self.assertTrue(names.clean(name + suffix).startswith('_'))
        self.assertEqual(names.clean('part.  '), 'part')
        self.assertNotIn(':', names.clean('a:b'))

    def test_component_limits_with_emoji_and_suffix(self):
        allocator = names.Names()
        base = names.clean('😀' * 200)
        allocated = allocator.claim_group('', base, names.design_suffixes(3), 'file:a')
        for suffix in names.design_suffixes(3):
            self.assertLessEqual(names.windows_length(allocated + suffix), 255)
            self.assertLessEqual(len((allocated + suffix).encode('utf-8')), 255)

    def test_output_root_limit_counts_utf16(self):
        self.assertIsNotNone(names.output_root_problem('C:\\' + '😀' * 100, 'win32'))

    def test_max_path_boundary(self):
        self.assertEqual(names.fusion_path('a' * 259), 'a' * 259)
        with self.assertRaises(ValueError):
            names.fusion_path('a' * 258 + '😀')
        self.assertTrue(names.long_path('C:\\' + 'a' * 260, True).startswith('\\\\?\\'))

    def test_cleaned_collisions_are_order_independent_and_resume(self):
        pairs = [('Part', 'part'), ('Café', 'Cafe\u0301'), ('a:b', 'a?b'),
                 ('😀', '😀'), ('///', '???'), ('ß' * 50, 'SS' * 50),
                 ('Part.', 'Part '), ('CON', '_CON'), ('x' * 110, 'x' * 111)]
        for pair in pairs:
            with self.subTest(pair=pair):
                mappings = []
                for reverse in (False, True):
                    with tempfile.TemporaryDirectory() as root:
                        exporter = Exporter(Path(root), None)
                        files = [fake.File(name, identity) for name, identity in zip(pair, ('a', 'b'))]
                        if reverse:
                            files.reverse()
                        data = fake.data(files)
                        def allocate():
                            from fusion_bulk_export.core import walk
                            options = ({'prepare': exporter.prepare_names}
                                       if hasattr(exporter, 'prepare_names') else {})
                            return {file.id: str(exporter.destination(hub, project, folders, file)[0])
                                    for hub, project, folders, file in walk(data, **options)}
                        first = allocate()
                        exporter.names = names.Names()
                        for file in files:
                            path = Path(first[file.id])
                            exporter.names.remember(dict(
                                id=file.id, kind='design', version=3,
                                base=path.name[:-3], location='Hub/Project',
                                identities=['hub:hub-1', 'project:project-1']))
                        files.reverse()
                        self.assertEqual(first, allocate())
                        self.assertEqual(len({names.fold(p) for p in first.values()}), 2)
                        mappings.append({key: Path(value).name for key, value in first.items()})
                self.assertEqual(*mappings)

    def test_sibling_folder_collision_order(self):
        from fusion_bulk_export.core import walk
        for pair in [('Parts', 'parts'), ('Café', 'Cafe\u0301'), ('a:b', 'a?b')]:
            results = []
            for reverse in (False, True):
                with tempfile.TemporaryDirectory() as root:
                    exporter = Exporter(Path(root), None)
                    folders = [fake.folder(name, [fake.File('Part', identity)], identity=identity)
                               for name, identity in zip(pair, ('a', 'b'))]
                    if reverse:
                        folders.reverse()
                    options = ({'prepare': exporter.prepare_names}
                               if hasattr(exporter, 'prepare_names') else {})
                    paths = {file.id: exporter.destination(hub, project, path, file)[1]['location']
                             for hub, project, path, file in walk(fake.data(folders=folders), **options)}
                    self.assertEqual(len({names.fold(p) for p in paths.values()}), 2)
                    results.append(paths)
            self.assertEqual(*results)

    def test_later_item_and_rename_cannot_take_recorded_paths(self):
        allocator = names.Names()
        allocator.remember(dict(id='a', kind='design', version=3, base='Part',
                                location='Hub/Project', identities=['hub:h', 'project:p']))
        # A later item, or an existing item renamed to the first item's name.
        for identity in ('file:new', 'file:renamed'):
            base = allocator.claim_group('Hub/Project', 'part',
                                         names.design_suffixes(3), identity)
            self.assertNotEqual(names.fold(base), names.fold('Part'))
        # A new version must still avoid the other item's recorded version paths.
        base = allocator.claim_group('Hub/Project', 'part', names.design_suffixes(4), 'file:new')
        allocator.claim_group('Hub/Project', 'Part', names.design_suffixes(4), 'file:a')
        self.assertEqual(allocator.taken['Hub/Project'][names.fold(base + ' v4.f3d')], 'file:new')

    def test_tagged_name_survives_new_version_before_other_design(self):
        allocator = names.Names()
        base = 'part~' + names.tag('file:b')
        allocator.remember(dict(id='b', kind='design', version=3, base=base,
                                location='Hub/Project', identities=['hub:h', 'project:p']))
        self.assertEqual(allocator.claim_group('Hub/Project', 'part',
                                              names.design_suffixes(4), 'file:b'), base)


class NamingProperties(unittest.TestCase):
    @staticmethod
    def corpus(seed):
        rng = random.Random(seed)
        fixed = ['CON', 'NUL', 'COM1', 'con.txt', 'NUL.tar.gz', 'COM1.step',
                 'part.', 'part ', '', '.', '..', '😀' * 300, 'x' * 500,
                 'Café', 'Cafe\u0301', 'Part', 'PART']
        fixed += [chr(code) for code in range(32)] + [chr(127)]
        alphabet = 'abcABC .<>:"/\\|?*éè😀\u0301' + ''.join(chr(i) for i in range(32))
        for _ in range(300):
            value = ''.join(rng.choice(alphabet) for _ in range(rng.randrange(1, 180)))
            fixed.extend((value, value.upper(), unicodedata.normalize('NFD', value)))
        return fixed

    def assert_portable(self, value):
        self.assertTrue(value)
        self.assertNotIn(value, ('.', '..'))
        self.assertIsNone(re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', value))
        self.assertEqual(value, value.rstrip(' .'))
        self.assertNotIn(value.split('.')[0].rstrip(' ').upper(), names.RESERVED)
        self.assertEqual(value, unicodedata.normalize('NFC', value))
        self.assertLessEqual(len(value.encode('utf-8')), 255)
        self.assertLessEqual(names.windows_length(value), 255)

    def test_seeded_folder_and_file_allocations(self):
        for seed in (17, 2026, 83191):
            values = self.corpus(seed)
            def allocate(suffixes):
                allocator = names.Names()
                mapping = {}
                paths = set()
                for index, value in enumerate(values):
                    base = names.clean(value)
                    self.assert_portable(base)
                    identity = 'item:%d' % index
                    result = allocator.claim_group('folder', base, suffixes, identity)
                    mapping[identity] = result
                    for suffix in suffixes:
                        full = result + suffix
                        self.assert_portable(full)
                        key = names.fold(full)
                        self.assertNotIn(key, paths)
                        paths.add(key)
                    self.assertEqual(result, allocator.claim_group(
                        'folder', base, suffixes, identity))
                return mapping
            for suffixes in ([''], ['.pdf'], names.design_suffixes(123)):
                with self.subTest(seed=seed, suffixes=suffixes):
                    self.assertEqual(allocate(suffixes), allocate(suffixes))

    def test_long_tags_fit_all_export_suffixes(self):
        for width in (4, 8, 64):
            for value in ('😀' * 300, 'é' * 300, 'a' * 300):
                allocator = names.Names()
                suffixes = names.design_suffixes(123)
                # Simulate occupied paths for each shorter candidate. The disk
                # callback also exercises fallback beyond the usual four digits.
                rejected = 0
                def available(full):
                    nonlocal rejected
                    if rejected < (4, 8, 64).index(width) + 1:
                        rejected += 1
                        return False
                    return True
                base = allocator.claim_group('folder', names.clean(value), suffixes,
                                             'item:collision', free=available)
                self.assertEqual(len(base.rsplit('~', 1)[1]), width)
                for suffix in suffixes:
                    self.assert_portable(base + suffix)
