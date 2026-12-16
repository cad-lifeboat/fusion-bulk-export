"""Terminal check progress and cancellation leave exported files alone."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import autorun
from tests.check_fixture import build


class CheckProgressTests(unittest.TestCase):
    def test_terminal_heartbeat_even_without_completed_items(self):
        stream = io.StringIO()
        with patch.object(stream, 'isatty', return_value=True), contextlib.redirect_stdout(stream):
            def immediate_thread(target, **kwargs):
                return Mock(start=Mock(side_effect=target))

            with patch.object(autorun.threading, 'Thread', side_effect=immediate_thread):
                with patch.object(autorun.threading.Event, 'wait', side_effect=[False, True]):
                    with autorun.check_progress():
                        pass
        self.assertIn('Checking exported files.', stream.getvalue())
        self.assertIn('Still checking: 0 items checked.', stream.getvalue())

    def test_redirected_output_has_no_progress(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), patch.object(autorun.threading, 'Thread') as thread:
            with autorun.check_progress():
                pass
        thread.assert_not_called()
        self.assertEqual(stream.getvalue(), '')

    def test_interrupt_returns_130_without_traceback_or_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = build(Path(folder), 1)
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            stream = io.StringIO()
            with patch.object(autorun.package_checks(), 'check_folder', side_effect=KeyboardInterrupt):
                with contextlib.redirect_stdout(stream):
                    self.assertEqual(autorun.check(root), 130)
            self.assertIn('Check stopped.', stream.getvalue())
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})

