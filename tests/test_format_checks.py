"""The checks of the optional design formats (checks.format_facts and check_folder)."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).parent.parent / 'FusionBulkExport'))
from fusion_bulk_export import checks  # noqa: E402


def stl_binary(triangles=2, cut=0):
    data = b'\0' * 80 + struct.pack('<I', triangles) + b'\0' * 50 * triangles
    return data[:len(data) - cut]


STL_ASCII = b'solid part\nfacet normal 0 0 1\nouter loop\nendloop\nendfacet\nendsolid part\n'


def iges(lines=3, last='T'):
    rows = ['%-72s%s%7d' % ('', 'S', 1), '%-72s%s%7d' % ('', 'G', 1), '%-72s%s%7d' % ('', 'D', 1)][:lines]
    rows.append('%-72s%s%7d' % ('S1G1D1P0', last, 1))
    return ('\n'.join(rows) + '\n').encode()


def threemf(path, members=('3D/3dmodel.model',)):
    with zipfile.ZipFile(path, 'w') as out:
        for name in members:
            out.writestr(name, '<model/>')


class FormatFactsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def facts(self, name, data, role):
        return checks.format_facts(self.write(name, data), role)

    def test_stl(self):
        self.assertEqual(self.facts('a.stl', stl_binary(), 'stl'), [])
        self.assertEqual(self.facts('b.stl', STL_ASCII, 'stl'), [])
        self.assertTrue(self.facts('c.stl', stl_binary(cut=10), 'stl'))
        self.assertTrue(self.facts('d.stl', STL_ASCII[:-20], 'stl'))
        self.assertTrue(self.facts('e.stl', stl_binary(0), 'stl'))
        self.assertEqual(self.facts('f.stl', b'', 'stl'), ['STL is empty'])
        # A binary STL whose header begins with "solid" is still binary.
        data = b'solid x'.ljust(80, b' ') + struct.pack('<I', 1) + b'\0' * 50
        self.assertEqual(self.facts('g.stl', data, 'stl'), [])

    def test_3mf(self):
        path = self.root / 'a.3mf'
        threemf(path)
        self.assertEqual(checks.format_facts(path, '3mf'), [])
        threemf(path, ('other.xml',))
        self.assertEqual(checks.format_facts(path, '3mf'), ['3MF has no 3D/3dmodel.model'])
        self.assertEqual(self.facts('b.3mf', b'PK\3\4 cut', '3mf'), ['3MF is not a zip'])
        self.assertEqual(self.facts('c.3mf', b'', '3mf'), ['3MF is empty'])

    def test_obj(self):
        self.assertEqual(self.facts('a.obj', b'# x\nv 0 0 0\nf 1 1 1\n', 'obj'), [])
        self.assertEqual(self.facts('b.obj', b'# x\nvn 0 0 1\n', 'obj'), ['OBJ holds no vertices'])
        self.assertEqual(self.facts('c.obj', b'mtllib c.mtl\nv 0 0 0\n', 'obj'), ['OBJ material file missing'])
        self.write('c.mtl', b'newmtl Steel\n')
        self.assertEqual(checks.format_facts(self.root / 'c.obj', 'obj'), [])
        self.assertEqual(self.facts('d.obj', b'', 'obj'), ['OBJ is empty'])

    def test_iges(self):
        self.assertEqual(self.facts('a.igs', iges(), 'iges'), [])
        self.assertEqual(self.facts('b.igs', iges(last='P'), 'iges'), ['IGES truncated (no terminate line)'])
        self.assertEqual(self.facts('c.igs', iges()[:-90], 'iges'), ['IGES line is not 80 columns'])
        self.assertEqual(self.facts('d.igs', b'', 'iges'), ['IGES is empty'])

    def test_sat(self):
        self.assertEqual(self.facts('a.sat', b'700 0 1 0\n16 Autodesk\n', 'sat'), [])
        self.assertEqual(self.facts('b.sat', b'garbage\n', 'sat'), ['SAT has no version line'])
        self.assertEqual(self.facts('c.sat', b'', 'sat'), ['SAT is empty'])
        self.assertEqual(self.facts('a.smt', b'\x01\x02binary', 'smt'), [])
        self.assertEqual(self.facts('b.smt', b'', 'smt'), ['SMT is empty'])

    def test_other_roles_are_not_checked(self):
        self.assertEqual(self.facts('a.mtl', b'', 'obj_material'), [])


class FolderTests(unittest.TestCase):
    def test_check_folder_counts_formats(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            step = ('ISO-10303-21;\nHEADER;\nFILE_SCHEMA((\'X\'));\nENDSEC;\nDATA;\n'
                    + '#1=MANIFOLD_SOLID_BREP(\'\',#2);\n' + '/* pad */\n' * 300 + 'ENDSEC;\nEND-ISO-10303-21;\n')
            with zipfile.ZipFile(root / 'a.f3d', 'w') as out:
                out.writestr('Manifest.dat', 'x')
                out.writestr('FusionAssetName[Active]/x', 'x')
            (root / 'a.step').write_text(step)
            (root / 'a.stl').write_bytes(stl_binary())
            (root / 'a.obj').write_bytes(b'v 0 0 0\n')
            (root / 'a.sat').write_bytes(b'')
            files = [dict(path='a.f3d', role='archive'), dict(path='a.step', role='step'),
                     dict(path='a.stl', role='stl'), dict(path='a.obj', role='obj'),
                     dict(path='a.sat', role='sat')]
            entry = dict(id='1', name='Secret', status='done', visible_solid_bodies=1, files=files)
            (root / 'manifest.json').write_text(json.dumps(dict(entries=[entry])))
            seen = []
            totals = checks.check_folder(root, show=lambda n, e, line, problems, notes: seen.append(problems))
        self.assertEqual((totals['formats_ok'], totals['formats_bad'], totals['failed_checks']), (2, 1, 1))
        self.assertEqual(seen, [['SAT is empty']])


if __name__ == '__main__':
    unittest.main()
