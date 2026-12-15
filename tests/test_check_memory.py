"""Large virtual exports exercise buffering without allocating large fixtures."""
from pathlib import Path
import sys
import tracemalloc
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent / 'FusionBulkExport'))
from fusion_bulk_export import checks  # noqa: E402


class SyntheticFile:
    """A seekable 1 GiB file with a prefix, repeated byte and suffix.

    Count bytes returned and the largest returned buffer. tracemalloc additionally
    counts copies and retained buffers made inside the checks.
    """
    size = 1 << 30

    def __init__(self, prefix, suffix, fill=b' '):
        self.prefix, self.suffix, self.fill = prefix, suffix, fill
        self.position = self.bytes_read = self.peak_buffer = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def seek(self, offset):
        self.position = offset

    def read(self, count=-1):
        if count < 0 or count > 2 * checks.CHUNK:
            raise AssertionError('unbounded read')
        start = self.position
        end = min(start + count, self.size)
        data = self.fill * (end - start)
        for offset, value in ((0, self.prefix), (self.size - len(self.suffix), self.suffix)):
            left, right = max(start, offset), min(end, offset + len(value))
            if left < right:
                data = data[:left - start] + value[left - offset:right - offset] + data[right - start:]
        self.position = end
        self.bytes_read += len(data)
        self.peak_buffer = max(self.peak_buffer, len(data))
        return data

    def readline(self, count=-1):
        start = self.position
        data = self.read(count)
        newline = data.find(b'\n')
        if newline >= 0:
            self.position = start + newline + 1
            data = data[:newline + 1]
        return data


class CheckMemoryTests(unittest.TestCase):
    def test_gigabyte_exports(self):
        cases = [
            ('step', b'ISO-10303-21;\nFILE_SCHEMA\n', b'END-ISO-10303-21;\n', b' ', []),
            ('stl', b'solid part\n', b'endsolid part\n', b' ', []),
            ('obj', b'v 0 0 0\n#', b'\n', b'x', []),
            ('obj', b'v 0 0 0\nmtllib ', b'\n', b' ', []),
            ('obj', b'v 0 0 0\nmtllib ', b'\n', b'x', ['OBJ material file missing']),
            ('iges', b' ' * 72 + b'T' + b' ' * 7, b'\n', b'\r', []),
            ('iges', b'', b'', b'x', ['IGES line is not 80 columns']),
            ('dxf', b'0\nSECTION\n', b'0\nEOF\n', b' ', []),
        ]
        for role, prefix, suffix, fill, expected in cases:
            with self.subTest(role=role, fill=fill):
                stream = SyntheticFile(prefix, suffix, fill)
                with patch.object(checks, 'open', return_value=stream), \
                     patch.object(checks.os, 'stat', return_value=SimpleNamespace(st_size=stream.size)):
                    tracemalloc.start()
                    try:
                        if role == 'step':
                            result, notes, solids = checks.step_facts('virtual')
                            self.assertEqual((notes, solids), ([], 0))
                        elif role == 'dxf':
                            result = checks.drawing_facts('virtual', role)
                        else:
                            result = checks.format_facts('virtual', role)
                        _, peak = tracemalloc.get_traced_memory()
                    finally:
                        tracemalloc.stop()
                self.assertEqual(result, expected)
                self.assertLess(peak, 6 * checks.CHUNK)
                self.assertLessEqual(stream.peak_buffer, checks.CHUNK)
                self.assertGreater(stream.bytes_read, 0)
                if role in ('step', 'obj') or (role == 'iges' and not expected):
                    self.assertEqual(stream.position, stream.size)
