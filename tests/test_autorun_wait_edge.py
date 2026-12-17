"""Terminal handoff tests with a deterministic fake add-in and clock."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_launcher import launcher


class WaitEdgeTests(unittest.TestCase):
    def scenario(self, kind):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed = root / 'addin'
            installed.mkdir()
            output = root / 'out'
            output.mkdir()
            job = installed / 'autorun.json'
            result = output / 'autorun-result.json'
            if kind == 'leftover':
                job.write_text(json.dumps(dict(output='previous', job_id='old')))
            tick = [0]
            beat = [False]
            def install(*args):
                job.write_text(json.dumps(dict(output=str(output))))
                return False
            def sleep(_):
                tick[0] += 5
                if kind == 'interrupt':
                    raise KeyboardInterrupt
                if kind in ('late', 'leftover', 'busy', 'deadline', 'partial_done') and tick[0] == (25 if kind == 'deadline' else 10):
                    job.rename(installed / 'autorun.json.last')
                    result.write_text(json.dumps(dict(counts={}, busy=kind == 'busy', errors=[dict(
                        error='Run this command again when it has finished.')] if kind == 'busy' else [])))
                if kind in ('dies', 'half_dies'):
                    if tick[0] == 5:
                        job.rename(installed / 'autorun.json.last')
                        beat[0] = True
                        if kind == 'half_dies':
                            result.write_text('{')
                    else:
                        beat[0] = False
                if kind == 'taken' and tick[0] == 5:
                    job.rename(installed / 'autorun.json.last')
                if kind == 'partial_done' and tick[0] == 5:
                    result.write_text('{')
                if kind == 'half':
                    result.write_text('{')
            original = launcher.wait
            def send(*args):
                return original(installed, output, 25, sleep=sleep, clock=lambda: tick[0],
                                running=lambda: False, hint_after=100)
            args = launcher.argparse.Namespace(command='inventory', timeout=25)
            stream = io.StringIO()
            with patch.object(launcher, 'exporting', return_value=False), \
                    patch.object(launcher, 'alive', side_effect=lambda _: beat[0]), \
                    patch.object(launcher, 'heartbeat', return_value={'busy': 'job'}), \
                    patch.object(launcher, 'install', side_effect=install), \
                    patch.object(launcher, 'send', side_effect=send), \
                    contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                try:
                    code = launcher._run_job(args, 'Darwin', output, installed)
                except SystemExit as error:
                    code = 1
                    print(error)
            self.assertFalse(job.exists())
            if kind == 'taken':
                self.assertTrue((installed / 'autorun.json.last').exists())
            return code, stream.getvalue()

    def test_fake_add_in_handoffs(self):
        for kind in ('never', 'late', 'dies', 'busy', 'half', 'leftover', 'interrupt', 'half_dies', 'deadline', 'partial_done', 'taken'):
            with self.subTest(kind=kind):
                code, text = self.scenario(kind)
                expected = 0 if kind in ('late', 'leftover', 'deadline', 'partial_done') else 77 if kind in ('dies', 'half_dies') else 130 if kind == 'interrupt' else 1
                self.assertEqual(code, expected)
                last = text.strip().splitlines()[-1]
                if code == 1 and kind != 'busy':
                    self.assertIn('status' if kind == 'taken' else 'withdrawn', last)
                    self.assertEqual(sum('Timed out' in line for line in text.splitlines()), 1)
                elif kind == 'busy':
                    self.assertIn('Run this command again', last)
                elif code == 77:
                    self.assertIn('again', last)
                elif code == 130:
                    self.assertIn('withdrawn', last)
                    self.assertEqual(text.strip().splitlines(), [last])
                else:
                    self.assertTrue(last)

    def test_invalid_timeout_environment(self):
        for value in ('0', '-1', 'no', '1e999', 'nan', 'inf'):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                stream = io.StringIO()
                with patch.dict(launcher.os.environ, AUTORUN_TIMEOUT_SECONDS=value), \
                        patch.object(launcher, 'start') as start, contextlib.redirect_stderr(stream):
                    self.assertEqual(launcher.main(['inventory', directory]), 1)
                start.assert_not_called()
                self.assertEqual(stream.getvalue().splitlines(),
                                 ['AUTORUN_TIMEOUT_SECONDS must be a finite positive number.'])

    def test_huge_finite_timeout(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(launcher.os.environ, AUTORUN_TIMEOUT_SECONDS='1e300'), \
                patch.object(launcher, 'start', return_value=0) as start:
            self.assertEqual(launcher.main(['inventory', directory]), 0)
            self.assertEqual(start.call_args.args[0].timeout, 1e300)

    def test_backwards_clock_and_deadline_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed = root / 'addin'
            installed.mkdir()
            output = root / 'out'
            output.mkdir()
            ticks = iter((100, 95, 100, 105))
            with patch.object(launcher, 'alive', return_value=False):
                with self.assertRaises(launcher.WaitTimeout):
                    launcher.wait(installed, output, 10, clock=lambda: next(ticks),
                                  sleep=lambda _: None, hint_after=100)
            result = output / 'autorun-result.json'
            def clock():
                result.write_text('{"counts": {}}')
                return 10
            # The second clock call creates the result just as the deadline is reached.
            calls = iter((0, 10))
            def arriving_clock():
                tick = next(calls)
                if tick:
                    clock()
                return tick
            with patch.object(launcher, 'summary', return_value=['Done.']), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.wait(installed, output, 10, clock=arriving_clock), 0)
