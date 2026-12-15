"""Fusion stuck inside one drawing's open: seen from outside (heartbeat + journal), the launcher's
way out with and without --restart-fusion, and the next run skipping that drawing."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.test_restart import FakeFusion, launcher, quiet

fake.install()
from fusion_bulk_export import core, fusion  # noqa: E402

STUCK = launcher.EXIT_STUCK


def journal_line(out, started, event='drawing-start'):
    with open(out / 'manifest.journal', 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(entry=dict(key='k', kind='drawing', status='crashed'), event=event,
                                     key='k', started=started)) + '\n')


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.out, self.installed = root / 'out', root / 'inst'
        self.out.mkdir()
        self.installed.mkdir()
        (self.installed / 'autorun.alive').write_text(json.dumps(dict(time=time.time(), busy='job')))

    def wait(self, polls_before_result=None, stuck_after=launcher.STUCK_SECONDS, start_at=None):
        polls = []

        def sleep(_):
            polls.append(1)
            if start_at is not None and len(polls) == 1:
                journal_line(self.out, time.time() - start_at)  # the drawing's open starts during the wait
            (self.installed / 'autorun.alive').write_text(json.dumps(dict(time=time.time(), busy='job')))
            if polls_before_result is not None and len(polls) == polls_before_result:
                (self.out / 'autorun-result.json').write_text(json.dumps(dict(mode='export', counts={}, errors=[])))
        return quiet(launcher.wait, self.installed, self.out, 86400, sleep=sleep, clock=lambda: 0,
                     running=lambda: True, stuck_after=stuck_after)

    def test_the_bound_is_fifteen_minutes(self):
        self.assertEqual(launcher.STUCK_SECONDS, 900)

    def test_a_drawing_open_for_too_long_stops_the_wait(self):
        status, out = self.wait(stuck_after=1, start_at=2)
        self.assertEqual(status, STUCK)
        self.assertEqual(out.strip(), 'Fusion has been stuck opening one drawing for 15 minutes.')

    def test_a_recent_drawing_is_waited_for(self):
        status, out = self.wait(polls_before_result=3, stuck_after=60, start_at=2)
        status, out = status, out
        self.assertEqual(status, 0)
        self.assertNotIn('stuck', out)

    def test_a_finished_drawing_is_not_stuck(self):
        old = time.time() - launcher.STUCK_SECONDS - 5
        journal_line(self.out, old)
        with open(self.out / 'manifest.journal', 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(dict(entry=dict(key='k', kind='drawing', status='done'))) + '\n')
        self.assertIsNone(launcher.drawing_since(self.out))
        status, _ = self.wait(polls_before_result=2)
        self.assertEqual(status, 0)

    def test_a_marker_from_before_this_command_is_ignored(self):
        journal_line(self.out, time.time() - 7200)
        self.assertEqual(launcher.drawing_since(self.out) < time.time() - 3600, True)
        # (an old marker is only a leftover when it predates the job; the add-in clears it at start)
        with patch.object(launcher.time, 'time', return_value=time.time() - 8000):
            status, _ = self.wait(polls_before_result=2)
        self.assertEqual(status, 0)

    def test_torn_or_missing_journal_means_nothing_in_progress(self):
        self.assertIsNone(launcher.drawing_since(self.out))
        (self.out / 'manifest.journal').write_text('{"entry": {"key"')
        self.assertIsNone(launcher.drawing_since(self.out))

    def test_without_restart_the_person_is_told_to_quit_fusion(self):
        journal_line(self.out, time.time() - launcher.STUCK_SECONDS - 5)
        with patch.object(launcher, 'install', return_value=False), patch.object(launcher, 'exporting', return_value=False), \
                patch.object(launcher, 'send', return_value=STUCK), patch.object(launcher, 'withdraw_job'), \
                patch.object(launcher, '_installer'):
            args = NS(command='export')
            status, out = quiet(launcher._run_job, args, 'macOS', self.out, self.installed)
        self.assertEqual(status, STUCK)
        self.assertIn('Force Quit', out)
        self.assertIn('run the same command again', out)


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)

    def runs(self, outcomes):
        remaining = list(outcomes)
        return (lambda: remaining.pop(0)), remaining

    def test_it_restarts_even_right_after_a_start(self):
        allowed, line = launcher.restart_decision(STUCK, {}, 0, 20, 0)
        self.assertTrue(allowed)
        self.assertIn('stuck opening one drawing', line)

    def test_polite_quit_works_then_it_carries_on(self):
        run, remaining = self.runs([STUCK, 0])
        fusion_ = FakeFusion()
        status, _ = quiet(launcher.with_restarts, run, fusion_, self.out)
        self.assertEqual((status, remaining, fusion_.actions), (0, [], ['quit', 'launch']))

    def test_a_stuck_fusion_that_will_not_quit_is_not_killed_unless_agreed(self):
        run, remaining = self.runs([STUCK, 0])
        fusion_ = FakeFusion(quits=False)
        status, out = quiet(launcher.with_restarts, run, fusion_, self.out)
        self.assertEqual(status, STUCK)
        self.assertEqual(fusion_.actions, ['quit'])
        self.assertIn('Fusion is stuck and did not quit', out)
        self.assertIn('Force Quit', out)
        self.assertEqual(remaining, [0])

    def test_with_force_agreed_it_ends_fusion_and_carries_on(self):
        run, remaining = self.runs([STUCK, 0])
        fusion_ = FakeFusion(quits=False)
        status, out = quiet(launcher.with_restarts, run, fusion_, self.out, force=True)
        self.assertEqual((status, remaining), (0, []))
        self.assertEqual(fusion_.actions, ['quit', 'kill', 'launch'])
        self.assertIn('ending it (--restart-fusion=force)', out)

    def test_the_restart_cap_ends_with_the_quit_line(self):
        run, _ = self.runs([STUCK])
        status, out = quiet(launcher.with_restarts, run, FakeFusion(), self.out, limit=0)
        self.assertEqual(status, STUCK)
        self.assertIn('Force Quit', out)

    def test_help_lists_the_status(self):
        self.assertIn('78', launcher.EXPORT_EPILOG)


class ResumeTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = NS(documents=fake.Documents())
        self.adapter = fusion.FusionAdapter(self.app)
        self.adapter.staging = core.Staging(self.root)
        self.file = fake.File(extension='f2d')
        self.addCleanup(patch.stopall)
        patch.object(fusion.adsk, 'doEvents', fake.do_events).start()
        patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0).start()
        patch.object(fusion.time, 'sleep', lambda _: None).start()

    def test_the_start_is_journaled_with_its_time_and_no_name(self):
        seen = []
        real = self.adapter.export_drawing

        def blocked(*args, **kwargs):
            seen.append((self.root / 'manifest.journal').read_text(encoding='utf-8'))
            seen.append(launcher.drawing_since(self.root))
            raise KeyboardInterrupt  # Fusion never comes back; the run ends here
        self.adapter.export_drawing = blocked
        data = fake.data([self.file])
        before = time.time()
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        with self.assertRaises(KeyboardInterrupt):
            exporter.run(data)
        record = json.loads(seen[0].splitlines()[-1])
        self.assertEqual(record['event'], 'drawing-start')
        self.assertGreaterEqual(record['started'], before)
        self.assertEqual(seen[1], record['started'])
        self.assertIn('stopped responding', record['entry']['error'])
        self.adapter.export_drawing = real

    def test_the_next_run_skips_it_as_crashed_until_retry(self):
        self.test_the_start_is_journaled_with_its_time_and_no_name()
        (self.root / 'export.lock').unlink(missing_ok=True)
        data = fake.data([self.file])
        calls = self.file.calls
        exporter = core.Exporter(self.root, self.adapter)
        exporter.drawings = True
        exporter.run(data)
        entry = [e for e in exporter.manifest['entries'] if e.get('kind') == 'drawing'][0]
        self.assertEqual(entry['status'], 'crashed')
        self.assertIn('stopped responding', entry['error'])
        self.assertEqual(self.file.calls, calls)
        exporter.retry_drawings = True
        exporter.run(data)
        self.assertEqual([e for e in exporter.manifest['entries'] if e.get('kind') == 'drawing'][0]['status'], 'done')


if __name__ == '__main__':
    unittest.main()


class DrawingHelperTests(unittest.TestCase):
    """--restart-fusion ends the drawing helpers a Fusion that was ended left behind, and only those."""
    def test_only_helpers_of_a_gone_fusion(self):
        listing = [(100, '/Applications/Autodesk Fusion.app/Contents/MacOS/Autodesk Fusion'),
                   (200, '/x/AcCoreConsole -connectedWindow 100 /loadStartupApps /i a.dwg'),
                   (300, '/x/AcCoreConsole -connectedWindow 999 /loadStartupApps /i b.dwg'),
                   (400, 'C:\\x\\AcCoreConsole.exe -connectedWindow 998 /i c.dwg'),
                   (500, '/usr/bin/vim -connectedWindow 997')]
        self.assertEqual(launcher.orphan_helpers(listing), [300, 400])

    def test_restart_ends_helpers_before_launch(self):
        class Fusion:
            def __init__(self):
                self.actions, self.alive, self.now = [], True, 0.0
            def running(self):
                return self.alive
            def quit(self):
                self.actions.append('quit')
                self.alive = False
            def end_helpers(self):
                self.actions.append('helpers')
            def launch(self):
                self.actions.append('launch')
                self.alive = True
            def started_since(self, moment):
                return True
            def sleep(self, seconds):
                self.now += seconds
            def clock(self):
                return self.now
        fusion = Fusion()
        self.assertIsNone(launcher.restart_fusion(fusion, launcher.EXIT_STUCK, False))
        self.assertEqual(fusion.actions, ['quit', 'helpers', 'launch'])
