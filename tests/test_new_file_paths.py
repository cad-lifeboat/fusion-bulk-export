"""The drawing, extra-format and OBJ material files follow the same Windows path rules as the
.f3d and .step: every suffix is claimed with the design's name, two designs that shorten to the
same stem never share a file, and the OBJ's "mtllib" line names the final .mtl."""
import os
from pathlib import Path
import tempfile
import unittest

from tests import fake_adsk as fake
from fusion_bulk_export import checks, names, staging

fake.install()
from fusion_bulk_export import fusion  # noqa: E402

LONG = 'A' * 150
DRAWING_SUFFIXES = [' v3.' + fmt for fmt in ('dxf', 'dwg', 'pdf', 'png')]


class SuffixCoverageTests(unittest.TestCase):
    def test_every_extra_format_suffix_is_claimed_with_the_design(self):
        claimed = set(names.DESIGN_SUFFIXES)
        for extension in [suffix for _, suffix in fusion.EXTRA_FORMATS.values()] + ['.mtl']:
            self.assertIn(extension, claimed)

    def test_long_names_that_shorten_alike_never_share_any_file(self):
        taken = names.Names()
        suffixes = names.design_suffixes(3)
        first = taken.claim_group('Hub', names.clean(LONG + 'x'), suffixes, 'file:1')
        second = taken.claim_group('Hub', names.clean(LONG + 'y'), suffixes, 'file:2')
        self.assertNotEqual(first, second)
        one = {names.fold(first + s) for s in suffixes}
        two = {names.fold(second + s) for s in suffixes}
        self.assertFalse(one & two)
        for base in (first, second):
            for suffix in suffixes:
                if suffix.endswith(names.LINKED_SUFFIX):
                    continue
                self.assertLessEqual(len(base + suffix), names.NAME_LIMIT + 14)

    def test_drawings_that_shorten_alike_never_share_any_file(self):
        taken = names.Names()
        first = taken.claim_group('P', names.clean(LONG + 'x', 64), DRAWING_SUFFIXES, 'file:1')
        second = taken.claim_group('P', names.clean(LONG + 'y', 64), DRAWING_SUFFIXES, 'file:2')
        self.assertNotEqual(first, second)

    def test_a_design_and_a_drawing_of_one_name_do_not_overwrite_each_other(self):
        taken = names.Names()
        design = taken.claim_group('P', 'Part', names.design_suffixes(3), 'file:1')
        drawing = taken.claim_group('P', 'Part', DRAWING_SUFFIXES, 'file:2')
        self.assertEqual(design, 'Part')
        self.assertNotEqual(drawing, design)  # ' v3.png' is the design's thumbnail too


class ObjMaterialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.staging = staging.Staging(self.root)

    def stage(self, line=b'mtllib %s\n', eol=b'\n'):
        obj = self.staging.path('.obj')
        mtl = obj[:-4] + '.mtl'
        Path(mtl).write_bytes(b'newmtl Steel\n')
        text = b'# obj' + eol + line.replace(b'\n', eol) % os.path.basename(mtl).encode() + b'v 0 0 0' + eol
        Path(obj).write_bytes(text)
        return obj

    def place(self, stem_name, **kwargs):
        stem = self.root / stem_name
        placed = fusion.place_obj(self.staging, self.stage(**kwargs), str(stem))
        self.assertEqual([Path(p).name for p in placed], [stem_name + '.obj', stem_name + '.mtl'])
        return stem

    def test_the_line_names_the_final_material_file(self):
        for name in ('Part v3', 'Bracket été~1a2b v12', 'Teil Größe 部品 v1', 'Name with  two  spaces v2'):
            stem = self.place(name)
            data = Path(str(stem) + '.obj').read_bytes()
            self.assertIn(('mtllib %s.mtl\n' % name).encode('utf-8'), data)
            self.assertEqual(Path(str(stem) + '.mtl').read_bytes(), b'newmtl Steel\n')
            self.assertEqual(checks._obj_problems(str(stem) + '.obj'), [])

    def test_a_shortened_collision_suffixed_stem_is_what_is_written(self):
        taken = names.Names()
        taken.claim_group('', 'Same', names.design_suffixes(3), 'file:1')
        base = taken.claim_group('', 'Same', names.design_suffixes(3), 'file:2')
        self.assertNotEqual(base, 'Same')
        stem = self.place(base + ' v3')
        self.assertIn(('mtllib %s v3.mtl' % base).encode(), Path(str(stem) + '.obj').read_bytes())

    def test_windows_line_endings_and_a_tab_are_kept_working(self):
        stem = self.place('Part v3', line=b'mtllib\t%s\n', eol=b'\r\n')
        self.assertIn(b'mtllib Part v3.mtl\r\n', Path(str(stem) + '.obj').read_bytes())

    def test_a_lone_line_naming_another_file_is_still_pointed_at_ours(self):
        obj = self.staging.path('.obj')
        Path(obj[:-4] + '.mtl').write_bytes(b'newmtl A\n')
        Path(obj).write_bytes(b'mtllib something else.mtl\nv 0 0 0\n')
        fusion.place_obj(self.staging, obj, str(self.root / 'Part v3'))
        self.assertIn(b'mtllib Part v3.mtl\n', (self.root / 'Part v3.obj').read_bytes())

    def test_an_obj_without_a_material_file_is_placed_alone(self):
        obj = self.staging.path('.obj')
        Path(obj).write_bytes(b'v 0 0 0\n')
        placed = fusion.place_obj(self.staging, obj, str(self.root / 'Part v3'))
        self.assertEqual([Path(p).name for p in placed], ['Part v3.obj'])

    def test_a_stem_past_260_characters_is_placed_through_the_long_form(self):
        folder = self.root / ('d' * 60) / ('e' * 60) / ('f' * 60)
        os.makedirs(names.long_path(folder))
        stem = folder / ('Long ' * 12 + 'v3')
        placed = fusion.place_obj(self.staging, self.stage(), str(stem))
        for path in placed:
            self.assertTrue(os.path.isfile(names.long_path(path)))

    def test_windows_long_forms_for_every_new_suffix(self):
        stem = 'C:\\' + 'x' * 250 + '\\' + 'Part v3'
        for suffix in ('.dxf', '.dwg', '.pdf', '.igs', '.sat', '.smt', '.stl', '.3mf', '.obj', '.mtl', '.usdz'):
            self.assertEqual(names.long_path(stem + suffix, windows=True), '\\\\?\\' + stem + suffix)
            with self.assertRaises(ValueError):
                names.fusion_path(stem + suffix, windows=True)


if __name__ == '__main__':
    unittest.main()
