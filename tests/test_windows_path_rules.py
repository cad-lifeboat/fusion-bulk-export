"""Exercise Windows path rules on Linux without touching a Windows file system."""
import ntpath
import unittest
from pathlib import PureWindowsPath
from unittest.mock import Mock, patch

from tests import fake_adsk as fake
from tests.test_launcher import launcher
from fusion_bulk_export import core, names, report


class WindowsPathRulesTests(unittest.TestCase):
    def exporter(self, root):
        exporter = object.__new__(core.Exporter)
        exporter.root = PureWindowsPath(root)
        exporter.platform = 'win32'
        return exporter

    def test_report_boundary_uses_full_windows_path(self):
        for root in ('C:\\', 'C:\\out', 'C:\\out\\',
                     '\\\\server\\share\\out', '\\\\server\\share\\out\\'):
            for length in (259, 260):  # Windows' 260 counts the closing NUL
                with self.subTest(root=root, length=length), patch.object(core.os, 'path', ntpath):
                    exporter = self.exporter(root)
                    relative = 'x' * (length - len(ntpath.join(root, '')) - 4) + '.f3d'
                    full = ntpath.join(root, relative)
                    self.assertEqual(len(full), length)
                    for field in ('files', 'thumbnail'):
                        entry = dict(status='done', long_path=True)
                        info = dict(path=relative)
                        entry[field] = [info] if field == 'files' else info
                        exporter.mark_long_path(entry)
                        self.assertEqual(bool(entry.get('long_path')), length > 259)
                        self.assertEqual(report.long_path_count(dict(entries=[entry])), int(length > 259))

    def test_output_root_boundary_and_normalization(self):
        for prefix in ('C:\\', '\\\\server\\share\\'):
            for length in (200, 201):
                root = prefix + 'x' * (length - len(prefix))
                for suffix in ('', '\\', '\\\\'):
                    with self.subTest(prefix=prefix, length=length, suffix=suffix), \
                            patch.object(names.sys, 'platform', 'win32'), \
                            patch.object(core.os, 'path', ntpath):
                        absolute = names.absolute_path(root + suffix)
                        self.assertEqual(absolute, ntpath.normpath(root))
                        self.assertEqual(bool(names.output_root_problem(absolute)), length > 200)
                        with patch.object(launcher, 'system', return_value='Windows'):
                            self.assertEqual(bool(launcher.root_problem(absolute)), length > 200)
        self.assertIsNone(names.output_root_problem(names.absolute_path('C:\\', ntpath), 'win32'))

    def test_report_measures_allocated_shortened_names(self):
        exporter = self.exporter('C:\\out\\')
        exporter.names = names.Names()
        exporter.holders = {}
        exporter.free = Mock(return_value=True)
        exporter.make_directory = Mock(return_value=True)
        exporter.longest_suffix = Mock(return_value='.step')
        data = fake.data([fake.File('x' * 180, 'item')])
        hub, project, folders, file = next(iter(core.walk(data)))
        with patch.object(core.os, 'path', ntpath):
            stem, facts = exporter.destination(hub, project, folders, file)
            self.assertEqual(facts['base'], 'x' * exporter.name_limit)
            self.assertFalse(facts['shortened'])
            relative = str(stem.relative_to(exporter.root)) + '.step'
            entry = dict(files=[dict(path=relative)])
            exporter.mark_long_path(entry)
        self.assertLess(len(str(stem) + '.step'), 260)
        self.assertNotIn('long_path', entry)
