"""Portable names and deterministic path allocation, without Fusion."""
import tempfile
import unittest
from pathlib import Path

from tests import fake_adsk as fake
from fusion_bulk_export import names
from fusion_bulk_export.core import Exporter


class NamesTests(unittest.TestCase):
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
