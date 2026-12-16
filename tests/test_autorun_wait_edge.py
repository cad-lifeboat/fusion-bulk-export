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
                if kind in ('late', 'leftover', 'busy') and tick[0] == 10:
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
            return code, stream.getvalue()

    def test_fake_add_in_handoffs(self):
        for kind in ('never', 'late', 'dies', 'busy', 'half', 'leftover', 'interrupt', 'half_dies'):
            with self.subTest(kind=kind):
                code, text = self.scenario(kind)
                expected = 0 if kind in ('late', 'leftover') else 77 if kind in ('dies', 'half_dies') else 130 if kind == 'interrupt' else 1
                self.assertEqual(code, expected)
                last = text.strip().splitlines()[-1]
                if code == 1 and kind != 'busy':
                    self.assertIn('run the same command again', last)
                elif kind == 'busy':
                    self.assertIn('Run this command again', last)
                elif code == 77:
                    self.assertIn('again', last)
                elif code == 130:
                    self.assertIn('withdrawn', last)
                else:
                    self.assertTrue(last)
