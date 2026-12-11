"""Where a design's time goes: core.Phases laps, the export.log "timing" line, the run's
step_seconds totals in runs[], and the "Time per design" line of autorun status."""
import importlib.util
import json
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake
from fusion_bulk_export.core import Exporter, Phases

fake.install()
from fusion_bulk_export import fusion  # noqa: E402
from fusion_bulk_export.fusion import FusionAdapter  # noqa: E402

spec = importlib.util.spec_from_file_location('autorun_launcher_timing',
                                              Path(__file__).parent.parent / 'scripts' / 'autorun.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class PhasesTests(unittest.TestCase):
    def test_laps_add_the_time_since_the_previous_lap(self):
        moments = iter([0.0, 1.0, 1.5, 4.0, 4.25])
        phases = Phases(lambda: next(moments))
        phases.lap('open')
        phases.lap('f3d')
        phases.lap('open')
        phases.lap('step')
        self.assertEqual(dict(phases), {'open': 3.5, 'f3d': 0.5, 'step': 0.25})
        self.assertEqual(phases.line(), 'open=3.5 f3d=0.5 step=0.2')

    def test_start_forgets_the_previous_design(self):
        moments = iter([0.0, 2.0, 10.0, 11.0])
        phases = Phases(lambda: next(moments))
        phases.lap('open')
        phases.start()
        phases.lap('step')
        self.assertEqual(dict(phases), {'step': 1.0})


class RunTimingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = NS(documents=fake.Documents())
        for kept in (fusion.LEFT_OPEN, fusion.BROKEN, fake.PENDING):
            kept.clear()
            self.addCleanup(kept.clear)
        events = patch.object(fusion.adsk, 'doEvents', fake.do_events)
        events.start()
        self.addCleanup(events.stop)

    def test_each_design_logs_its_steps_and_the_run_sums_them(self):
        Exporter(self.root, FusionAdapter(self.app)).run(fake.data([fake.File('A', 'a'), fake.File('B', 'b')]))
        log = (self.root / 'export.log').read_text(encoding='utf-8')
        lines = [line for line in log.splitlines() if ' timing ' in line]
        self.assertEqual(len(lines), 2)
        for line in lines:
            for step in ('references=', 'link_tree=', 'open=', 'f3d=', 'step=', 'close=', 'record='):
                self.assertIn(step, line)
        run = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))['runs'][-1]
        self.assertEqual(run['step_designs'], 2)
        self.assertTrue({'open', 'f3d', 'step', 'close'} <= set(run['step_seconds']))
        self.assertTrue(all(seconds >= 0 for seconds in run['step_seconds'].values()))

    def test_links_are_read_once_per_design(self):
        assembly = fake.File('Assembly', 'assembly', references=2)
        reads = []
        links = assembly.childReferences

        class Counted:  # each listing of the links asks Fusion (the cloud) for its count first
            @property
            def count(self):
                if 'fake_adsk' not in sys._getframe(1).f_code.co_filename:  # not Fusion's own open
                    reads.append(assembly.id)
                return links.count

            def item(self, index):
                return links.item(index)
        assembly.childReferences = Counted()
        Exporter(self.root, FusionAdapter(self.app)).run(fake.data([assembly]))
        self.assertEqual(reads.count(assembly.id), 1)


class StatusLineTests(unittest.TestCase):
    def test_average_per_design_by_step(self):
        run = dict(step_designs=4, step_seconds=dict(references=2.0, open=40.0, step=20.0, f3d=4.0, close=2.0))
        self.assertEqual(launcher.step_line(run),
                         'Time per design (last run, 4 designs): 17.0 s: opening 10.0 s, STEP 5.0 s, .f3d 1.0 s, '
                         'and other 1.0 s')

    def test_nothing_without_totals(self):
        self.assertIsNone(launcher.step_line({}))
        self.assertIsNone(launcher.step_line(dict(step_designs=0, step_seconds={})))


if __name__ == '__main__':
    unittest.main()
