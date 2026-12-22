"""A Linux file system that refuses long paths unless long_path handled them."""
import builtins
from contextlib import ExitStack
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote
from html.parser import HTMLParser
from types import SimpleNamespace as NS

from tests import fake_adsk as fake
fake.install()
from fusion_bulk_export import names
from fusion_bulk_export import checks, f3z, report
from fusion_bulk_export.core import Exporter
from fusion_bulk_export.fusion import FusionAdapter


class Extended(str):
    """Stand-in for Windows' extended path prefix, usable on Linux."""


class LongPaths(Exporter):
    """Keeps every folder on Windows too, as where nothing shorter fits (a very long output folder)."""
    def placed(self, hub, project, folders, base, suffixes):
        return self.segments(hub, project, folders), base


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ('href', 'src') and value and not value.startswith(('#', 'https:', 'http:', 'data:')):
                self.paths.append(unquote(value))


class LongPathRunTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)

    def test_export_resume_bundle_move_and_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assembly = fake.File('Assembly # % é', 'assembly', references=1)
            part = assembly.childReferences.items[0]
            folder = fake.folder('deep' * 20, files=[part, assembly])
            for _ in range(3):
                folder = fake.folder('nested' * 12, folders=[folder])
            data = fake.data(folders=[folder])
            adapter = FusionAdapter(NS(documents=fake.Documents()))
            guarded = []

            def guard(function):
                def call(path, *args, **kwargs):
                    if isinstance(path, (str, bytes, os.PathLike)) and len(os.fsdecode(path)) >= 260:
                        caller = sys._getframe(1).f_code.co_filename
                        # stdlib operations derive child paths from the supplied prefix;
                        # Linux string joins drop our marker, unlike a real Windows prefix.
                        internal = caller.startswith('<frozen ') or Path(caller).name in ('zipfile.py', '__init__.py', 'tempfile.py')
                        if not isinstance(path, Extended) and not internal:
                            raise OSError('unprefixed long path')
                        guarded.append(1)
                    return function(path, *args, **kwargs)
                return call

            with ExitStack() as stack:
                for module in list(sys.modules.values()):
                    if getattr(module, '__name__', '').startswith('fusion_bulk_export') and hasattr(module, 'long_path'):
                        stack.enter_context(patch.object(module, 'long_path', lambda path, real=module.long_path: Extended(real(path))))
                for module, attribute in ((os, 'stat'), (builtins, 'open'), (io, 'open')):
                    stack.enter_context(patch.object(module, attribute, guard(getattr(module, attribute))))
                exporter = LongPaths(root, adapter)
                counts = exporter.run(data, step=False)
                self.assertEqual(counts['exported'], 2)
                paths = [info['path'] for entry in exporter.manifest['entries'] for info in entry['files']]
                self.assertTrue(all(len(str(root / path)) > 260 for path in paths))
                exporter = LongPaths(root, adapter)
                counts = exporter.run(data, f3z_bundles=True)
                self.assertIn('archive', adapter.keep_roles)
                self.assertEqual(exporter.run_info['f3z']['built'], 1)
                self.assertEqual(f3z.bundle_folder(root)['up_to_date'], 1)
                self.assertEqual(checks.check_folder(root)['failed_checks'], 0)
                assembly.versionNumber += 1
                exporter = LongPaths(root, adapter)
                exporter.run(data, f3z_bundles=True)
                moved = [info for entry in exporter.manifest['entries'] for info in entry.get('moved_files', [])]
                self.assertTrue(moved)
                for info in moved:
                    self.assertTrue(info['moved_to'].startswith('Older versions/'))
                    self.assertEqual(checks.file_sha256(root / info['moved_to']), info['sha256'])
                self.assertEqual(checks.check_folder(root)['failed_checks'], 0)
                page, _ = report.write(exporter)
                links = Links()
                links.feed(page.read_text(encoding='utf-8'))
                self.assertTrue(any(len(str(root / path)) > 260 for path in links.paths))
                for path in links.paths:
                    self.assertTrue(os.path.exists(Extended(names.long_path(root / path))))
                self.assertTrue(guarded)


class LinkedOutputTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)

    @unittest.skipIf(sys.platform == 'win32', 'links need special rights; CI reaches its folder by a short name')
    def test_output_folder_reached_through_a_link_keeps_finished_files(self):
        # As with a mapped network drive: the real location differs from the path given.
        with tempfile.TemporaryDirectory() as temporary:
            real = Path(temporary) / 'real'
            real.mkdir()
            link = Path(temporary) / 'link'
            link.symlink_to(real, target_is_directory=True)
            data = fake.data([fake.File('Part', 'part')])
            adapter = FusionAdapter(NS(documents=fake.Documents()))
            Exporter(link, adapter).run(data, step=False)
            Exporter(link, adapter).run(data, step=True)
            self.assertIn('archive', adapter.keep_roles)
