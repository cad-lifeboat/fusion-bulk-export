"""Bundle progress, real SIGINT cleanup, and resuming without Fusion."""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import autorun
from tests.test_f3z import Folder, ref


class BundleProgressTests(unittest.TestCase):
    def test_terminal_and_redirected_progress(self):
        stream = io.StringIO()
        with patch.object(stream, 'isatty', return_value=True), contextlib.redirect_stdout(stream):
            with patch.object(autorun.threading, 'Thread', side_effect=lambda target, **kw: Mock(start=target)):
                with patch.object(autorun.threading.Event, 'wait', side_effect=[False, True]):
                    with autorun.check_progress('bundle'):
                        pass
        self.assertIn('Still building: 0 assemblies done.', stream.getvalue())
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), patch.object(autorun.threading, 'Thread') as thread:
            with autorun.check_progress('bundle'):
                pass
        thread.assert_not_called()
        self.assertEqual(stream.getvalue(), '')

    def test_real_interrupts_and_resume(self):
        # Deliver real SIGINT inside reads, archive writes, publication, and report writes.
        for point in ('read', 'write', 'published', 'manifest', 'report'):
            with self.subTest(point=point), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                fixture = Folder(root)
                fixture.design('child', 'child')
                for number in range(3):
                    fixture.design(str(number), str(number), references=[ref('child', 'child')])
                fixture.save()
                before = {p: hashlib.sha256(p.read_bytes()).digest() for p in root.rglob('*.f3d')}
                worker = '''
import os, signal, sys
from pathlib import Path
from unittest.mock import patch
from scripts import autorun
f = autorun.package_module('f3z')
point = sys.argv[2]
def interrupt(*a, **kw):
    signal.raise_signal(signal.SIGINT)
if point == 'read':
    target, name = f.Builder, 'roles'
elif point == 'write':
    target, name = f.Builder, 'write'
elif point == 'published':
    target, name = f.Builder, 'set_time'
elif point == 'manifest':
    target, name = autorun.package_module('core'), 'replace_manifest'
else:
    target, name = autorun.package_module('report'), '_write'
    original = target._write
    def interrupt(path, text, encoding):
        with patch.object(os, 'replace', side_effect=lambda *a: signal.raise_signal(signal.SIGINT)):
            original(path, text, encoding)
with patch.object(target, name, side_effect=interrupt):
    sys.exit(autorun.bundle(Path(sys.argv[1])))
'''
                result = subprocess.run([sys.executable, '-c', worker, folder, point], capture_output=True, text=True)
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertEqual(result.stdout, 'Stopped. The finished .f3z files are kept; run it again for the rest.\n')
                self.assertEqual(result.stderr, '')
                self.assertFalse(list(root.rglob('*.tmp')))
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(autorun.bundle(root), 0)
                self.assertEqual(len(list(root.rglob('*.f3z'))), 3)
                self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).digest() for p in before})
