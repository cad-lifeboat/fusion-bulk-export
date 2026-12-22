"""errors.mask keeps names and paths out of errors.log and the copyable dialog text."""
import unittest

from tests import fake_adsk as fake

fake.install()

from fusion_bulk_export import errors  # noqa: E402

MARKERS = ['Zq Marker', "Zq O'Marker", 'Zq Märker Ünï', 'ZqMarker', 'Zq 設計 Marker']
SEPARATORS = ['/', '\\']
SHAPES = [
    '{name}{sep}part.f3d',
    '{sep}{name}{sep}part.f3d',
    'C:{sep}Users{sep}{name}{sep}part.f3d',
    'a{sep}{name}{sep}b{sep}part.f3d',
    '..{sep}{name}{sep}part.f3d',
    '"{name}{sep}part.f3d"',
    "'{name}{sep}part.f3d'",
    '{name}{sep}',
]
FRAMES = [
    '{path}',
    'Could not open {path}',
    'Could not open {path} for reading',
    'Could not open {path}\nsecond line',
    'first line\nCould not open {path}',
    'Failed: {path}',
    'Could not move {path} to {path}',
]


class MaskTests(unittest.TestCase):
    def test_no_marker_survives(self):
        for name in MARKERS:
            for sep in SEPARATORS:
                for shape in SHAPES:
                    path = shape.format(name=name, sep=sep)
                    for frame in FRAMES:
                        text = frame.format(path=path)
                        for result in (errors.mask(text), errors.message_of(ValueError(text)),
                                       errors.describe(ValueError(text))):
                            with self.subTest(text=text):
                                self.assertNotIn('Zq', result)
                                self.assertNotIn('Marker', result)
                                self.assertNotIn('rker', result)
                                self.assertNotIn('part.f3d', result)

    def test_stray_apostrophe_inside_a_path(self):
        self.assertNotIn('Design', errors.mask("could not open /a/Zq O'Neil Design/x.f3d"))

    def test_readable_parts_stay(self):
        self.assertEqual(errors.mask('could not move /Users/me/x.step'), 'could not move <path>')
        self.assertEqual(errors.mask('bad value: "Zq Marker" at line 12'), 'bad value: <...> at line 12')
        self.assertEqual(errors.mask('no hubs'), 'no hubs')
        self.assertEqual(errors.describe(KeyError('Zq')).splitlines()[0], 'KeyError: <...>')
        self.assertEqual(errors.mask('[Errno 2] No such file: Zq Marker/part.f3d'), '[Errno 2] No such file: <path>')


if __name__ == '__main__':
    unittest.main()
