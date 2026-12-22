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
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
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

    def test_live_step_is_written_before_open_and_cleared_after_run(self):
        adapter = FusionAdapter(self.app)
        exporter = Exporter(self.root, adapter)
        seen = []
        original = adapter.acquire

        def acquire(*args, **kwargs):
            current = json.loads((self.root / 'progress.json').read_text(encoding='utf-8'))
            self.assertEqual(set(current), {'step', 'started'})
            self.assertEqual(current['step'], 'open')
            with patch.object(launcher.time, 'time', return_value=current['started'] + 130):
                self.assertIn('Current step: opening for 2 min 10 s, still working', launcher.summary(self.root))
            seen.append(current)
            return original(*args, **kwargs)

        with patch.object(adapter, 'acquire', side_effect=acquire):
            exporter.run(fake.data([fake.File('A', 'a')]))
        self.assertTrue(seen)
        self.assertEqual(json.loads((self.root / 'progress.json').read_text(encoding='utf-8')), {})
        self.assertFalse(any(line.startswith('Current step:') for line in launcher.summary(self.root)))

    def test_only_slow_designs_keep_step_seconds(self):
        exporter = Exporter(self.root, FusionAdapter(self.app))
        now = [0.0]
        exporter.clock = lambda: now[0]
        original = exporter.export_design

        def timed(*args, **kwargs):
            result = original(*args, **kwargs)
            seconds = 270.0 if now[0] == 0 else 60.0
            now[0] += seconds
            exporter.phases.clear()
            exporter.phases.update(open=seconds - 60, step=60.0)
            return result

        with patch.object(exporter, 'export_design', side_effect=timed):
            exporter.run(fake.data([fake.File('A', 'a'), fake.File('B', 'b')]))
        entries = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))['entries']
        slow = [e for e in entries if e.get('slow_seconds')]
        self.assertEqual(len(slow), 1)
        self.assertEqual(slow[0]['step_seconds'], dict(open=210.0, step=60.0))
        self.assertNotIn('step_seconds', next(e for e in entries if not e.get('slow_seconds')))
        from fusion_bulk_export import report
        page = report.render_html(dict(entries=entries), {}, {})
        self.assertIn('opening 210 s and STEP 60 s', page)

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


class ShowStepTests(unittest.TestCase):
    def exporter(self, root):
        exporter = object.__new__(Exporter)
        exporter.root, exporter.shown_step = Path(root), None
        return exporter

    def test_unchanged_step_is_not_written_again(self):
        with tempfile.TemporaryDirectory() as folder:
            exporter = self.exporter(folder)
            exporter.show_step({})
            path = Path(folder) / 'progress.json'
            path.unlink()
            exporter.show_step({})
            self.assertFalse(path.exists())
            exporter.show_step(dict(step='open', started=1))
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['step'], 'open')

    def test_a_file_that_cannot_be_written_does_not_fail_the_design(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'progress.json').mkdir()
            exporter = self.exporter(folder)
            exporter.show_step(dict(step='open', started=1))
            self.assertIsNone(exporter.shown_step)


class StatusLineTests(unittest.TestCase):
    def test_status_requires_live_lock_and_valid_progress(self):
        from tests.status_schema import validate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            progress = root / 'progress.json'
            lock = launcher.package_module('lock').FolderLock(root)
            now = launcher.time.time()
            valid = dict(step='step', started=now + 10, name='private')
            progress.write_text(json.dumps(valid))
            self.assertIsNone(launcher.live_progress(root))
            with patch.object(lock, 'clock', return_value=now):
                lock.acquire()
            try:
                with patch.object(launcher.time, 'time', return_value=now + 30):
                    facts = {}
                    self.assertIn('Current step: writing the STEP, 20 s', launcher.summary(root, facts))
                    self.assertEqual(facts['current_step'], dict(code=6, seconds=20))
                    validate(facts)
                    for value in ('', '{', 'null', '[]', '{}',
                                  json.dumps(dict(step='private', started=110)),
                                  json.dumps(dict(step='open', started=now - 1)),
                                  json.dumps(dict(step='open', started=now + 31)),
                                  json.dumps(dict(step='open', started=True)),
                                  json.dumps(dict(step='open', started=float('nan'))),
                                  json.dumps(dict(step='open', started=float('inf')))):
                        with self.subTest(value=value):
                            progress.write_text(value)
                            facts = {}
                            self.assertFalse(any(line.startswith('Current step:')
                                                 for line in launcher.summary(root, facts)))
                            self.assertNotIn('current_step', facts)
                    progress.write_text(json.dumps(valid))
                    with patch.object(launcher.time, 'time', return_value=now + 200):
                        self.assertIn('Current step: writing the STEP for 3 min 10 s, still working',
                                      launcher.summary(root))
                        with patch.object(type(lock), 'stale', return_value=True):
                            self.assertIsNone(launcher.live_progress(root))
                            self.assertFalse(any('still working' in line for line in launcher.summary(root)))
            finally:
                lock.release()

    def test_progress_clock_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock = launcher.package_module('lock').FolderLock(root)
            with patch.object(lock, 'clock', return_value=100):
                lock.acquire()
            try:
                for started, expected in ((100, 100), (200, 0), (201, None),
                                          (3600, None), (99, None), ('unreadable', None)):
                    with self.subTest(started=started):
                        (root / 'progress.json').write_text(json.dumps(dict(step='open', started=started)))
                        with patch.object(launcher.time, 'time', return_value=200):
                            result = launcher.live_progress(root)
                        self.assertEqual(result, None if expected is None else dict(code=3, seconds=expected))
            finally:
                lock.release()

    def test_average_per_design_by_step(self):
        run = dict(step_designs=4, step_seconds=dict(references=2.0, open=40.0, step=20.0, f3d=4.0, close=2.0))
        self.assertEqual(launcher.step_line(run),
                         'Time per design (last run, 4 designs): 17.0 s: opening 10.0 s, STEP 5.0 s, .f3d 1.0 s, '
                         'and other 1.0 s')

    def test_slow_design_summary_counts_the_largest_step_per_design(self):
        entries = [dict(slow_seconds=270, step_seconds=dict(open=210, step=60)),
                   dict(slow_seconds=90, step_seconds=dict(open=70, step=20)),
                   dict(slow_seconds=90, step_seconds=dict(step=80)),
                   dict(kind='drawing', slow_seconds=90)]
        self.assertEqual(launcher.words().slow_designs_line(entries), 'Slow designs: 3; mostly opening')
        self.assertEqual(launcher.words().slow_designs_line([dict(slow_seconds=90)]), 'Slow designs: 1')
        self.assertIsNone(launcher.words().slow_designs_line([]))

    def test_slow_report_accepts_old_entries_without_timings(self):
        from fusion_bulk_export import report
        rows = [dict(name='Example', project='', folder='', slow_seconds=90)]
        self.assertIn('Example', ''.join(report.slow_html(rows)))

    def test_nothing_without_totals(self):
        self.assertIsNone(launcher.step_line({}))
        self.assertIsNone(launcher.step_line(dict(step_designs=0, step_seconds={})))


class SlowStepHintTests(unittest.TestCase):
    def test_threshold_uses_unrounded_average(self):
        for run in ({}, dict(step_designs=0, step_seconds=dict(open=200)),
                    dict(step_designs=2, step_seconds={}),
                    dict(step_designs=2, step_seconds=dict(open=120)),
                    dict(step_designs=2, step_seconds=dict(open=119))):
            with self.subTest(run=run):
                self.assertIsNone(launcher.slow_step_hint(run))
        self.assertIsNotNone(launcher.slow_step_hint(
            dict(step_designs=2, step_seconds=dict(open=120.01))))

    def test_largest_step_gets_one_specific_hint(self):
        cases = {
            'open': ('Opening', 'large assemblies', 'slow connection', 'nothing to change'),
            'step': ('STEP', 'complex geometry', '--no-step only if', 'full assembly geometry',
                     'readable outside Fusion'),
            'formats': ('Other formats', 'drop unneeded formats', '--formats'),
            'close': ('Closing', 'freeing memory', '--restart-fusion'),
            'f3d': ('.f3d', 'native design archive'),
        }
        for step, fragments in cases.items():
            seconds = dict.fromkeys(cases, 10)
            seconds[step] = 100
            with self.subTest(step=step):
                hint = launcher.slow_step_hint(dict(step_designs=2, step_seconds=seconds))
                self.assertEqual(hint.count('Hint:'), 1)
                for fragment in fragments:
                    self.assertIn(fragment, hint)

    def test_unlisted_step_does_not_blame_a_smaller_step(self):
        hint = launcher.slow_step_hint(dict(step_designs=1, step_seconds=dict(record=70, step=1)))
        self.assertIn('Other work', hint)
        self.assertNotIn('--no-step', hint)

    def test_status_uses_only_last_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = dict(entries=[], runs=[
                dict(step_designs=1, step_seconds=dict(open=90)),
                dict(step_designs=2, step_seconds=dict(close=150))])
            path = root / 'manifest.json'
            path.write_text(json.dumps(manifest), encoding='utf-8')
            lines = launcher.summary(root)
            hints = [line for line in lines if line.startswith('Hint:')]
            self.assertEqual(len(hints), 1)
            self.assertIn('Closing', hints[0])
            manifest['runs'].append(dict(step_designs=0, step_seconds={}))
            path.write_text(json.dumps(manifest), encoding='utf-8')
            self.assertFalse(any(line.startswith('Hint:') for line in launcher.summary(root)))


if __name__ == '__main__':
    unittest.main()


class TimeLeftTests(unittest.TestCase):
    def test_rounding_and_unknown_totals(self):
        from fusion_bulk_export.words import minutes_left, time_left
        self.assertIsNone(minutes_left(None, 10, 60))
        self.assertIsNone(minutes_left(91, 9, 60))
        self.assertIsNone(minutes_left(0, 10, 60))
        self.assertEqual(minutes_left(90, 10, 61), 90)
        self.assertEqual(minutes_left(20, 10, 61), 20)
        self.assertIsNone(time_left(None))
        self.assertEqual(time_left(20), 'Time left: about 20 minutes')
        self.assertEqual(time_left(125), 'Time left: about 2 h 05 min')

    def test_designs_saved_by_an_earlier_run_are_not_counted(self):
        from fusion_bulk_export import core
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'inventory.json').write_text(json.dumps(dict(hubs={'h': dict(projects={
                'p': dict(files=[dict(extension='f3d')] * 40 + [dict(extension='pdf')])})})))
            entries = [dict(kind='design', status=status, key=json.dumps(['h', 'p', str(n), version]))
                       for n, version, status in ((1, 1, 'done'), (1, 2, 'done'), (2, 1, 'done'), (3, 1, 'failed'))]
            self.assertEqual(core.designs_to_export(Path(folder), dict(entries=entries), {('h', 'p'): 1},
                                                    core.Selection()), 38)
            self.assertIsNone(core.designs_to_export(Path(folder), {}, {('h', 'other'): 1}, core.Selection()))


class EstimateCallTests(RunTimingTests):
    def test_cached_total_adds_no_fusion_or_validation_calls(self):
        from fusion_bulk_export import core
        def run(cached):
            files = [fake.File(identity='item-%d' % n) for n in range(12)]
            data = fake.data(files)
            root = self.root / ('cached' if cached else 'unknown')
            root.mkdir()
            if cached:
                (root / 'inventory.json').write_text(json.dumps(dict(hubs={
                    str(h.id): dict(projects={str(p.id): dict(files=[
                        dict(extension='f3d') for _ in range(40)])
                        for p in h.dataProjects.items}) for h in data.dataHubs.items})))
            states = []
            with patch.object(core, 'collection', wraps=core.collection) as listing, \
                    patch.object(core.Exporter, 'valid', autospec=True, return_value=False) as valid, \
                    patch.object(core.checks, 'file_sha256', wraps=core.checks.file_sha256) as hashes:
                Exporter(root, FusionAdapter(self.app)).run(data, progress=states.append)
            return (listing.call_count, valid.call_count, hashes.call_count, sum(f.calls for f in files)), states
        unknown, hidden = run(False)
        cached, shown = run(True)
        self.assertEqual(unknown, cached)
        self.assertFalse(any(s.get('time_left') for s in hidden))
        self.assertTrue(any(s.get('time_left') for s in shown))
