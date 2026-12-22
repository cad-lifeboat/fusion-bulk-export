"""Progress redraws and event handling with the synthetic Fusion API."""
import unittest
from unittest.mock import patch

from tests import fake_adsk

fake_adsk.install()

from fusion_bulk_export.command import DialogProgress, bar, describe


class CountingDialog:
    wasCancelled = False

    def __init__(self):
        self.sets = dict(maximumValue=0, progressValue=0, message=0)

    def __setattr__(self, name, value):
        if name in ('maximumValue', 'progressValue', 'message'):
            self.sets[name] += 1
        object.__setattr__(self, name, value)


class DialogProgressTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.dialog = CountingDialog()
        self.updates = DialogProgress(self.dialog, clock=lambda: self.now)
        self.state = dict(phase='design', project=1, projects=1, project_name=None,
                          path=[], design=1, name=None, id='1', kind='design', elapsed=0)
        self.events = patch('adsk.doEvents').start()
        self.addCleanup(patch.stopall)

    def test_1000_call_burst(self):
        before = CountingDialog()
        for _ in range(1000):
            before.maximumValue, before.progressValue = bar(self.state)
            before.message = describe(self.state)
            self.updates.update(self.state)
        self.assertEqual(before.sets, dict(maximumValue=1000, progressValue=1000, message=1000))
        self.assertEqual(self.dialog.sets, dict(maximumValue=1, progressValue=1, message=1))
        self.assertEqual(self.events.call_count, 1000)
        self.state = dict(self.state, elapsed=10)
        self.updates.update(self.state)
        self.updates.finish()
        self.assertEqual(self.dialog.sets, dict(maximumValue=2, progressValue=2, message=2))
        self.assertEqual(self.dialog.message, describe(self.state))
        self.assertEqual(self.events.call_count, 1002)

    def test_interval_and_item_changes(self):
        self.updates.update(self.state)
        self.now = 0.249
        self.updates.update(self.state)
        self.assertEqual(self.dialog.sets['message'], 1)
        self.now = 0.25
        self.updates.update(self.state)
        self.assertEqual(self.dialog.sets['message'], 2)
        for key, value in [('id', '2'), ('path', ['']), ('project', 2), ('phase', 'listing')]:
            self.state = dict(self.state, **{key: value})
            self.updates.update(self.state)
        self.assertEqual(self.dialog.sets['message'], 6)
        self.assertEqual(self.events.call_count, 7)

    def test_cancellation_always_pumps_events(self):
        self.dialog.wasCancelled = True
        for _ in range(1000):
            self.assertTrue(self.updates.cancelled())
        self.assertEqual(self.events.call_count, 1000)
        self.assertEqual(sum(self.dialog.sets.values()), 0)

    def test_steps_redraw_immediately_and_elapsed_uses_injected_clock(self):
        self.state.update(step='open', step_started=0)
        self.updates.update(self.state)
        self.assertIn('opening, 0 s', self.dialog.message)
        self.now = 130
        self.updates.cancelled()
        self.assertIn('opening, 2 min 10 s', self.dialog.message)
        self.state.update(step='step', step_started=130)
        self.updates.update(self.state)
        self.assertIn('writing the STEP, 0 s', self.dialog.message)

    def test_warning_is_visible_before_blocking_call(self):
        self.state.update(step='open', step_started=0, design_started=0)
        self.updates.update(self.state)
        self.assertIn('Large designs can take minutes.', self.dialog.message)
        self.assertIn('Not Responding', self.dialog.message)

    def test_slow_design_keeps_largest_completed_step(self):
        self.state.update(step='step', step_started=190, design_started=0,
                          step_seconds={'open': 190})
        self.now = 190
        self.updates.update(self.state)
        self.assertIn('This design is slow: opening took 3 min 10 s.', self.dialog.message)
        self.assertIn('Still working: writing the STEP.', self.dialog.message)
        self.now = 400
        self.updates.update(self.state)
        self.assertIn('This design is slow: still writing the STEP after 3 min 30 s.', self.dialog.message)
        self.state.update(design_started=300, step_seconds={})
        self.now = 401
        self.updates.update(self.state)
        self.assertNotIn('This design is slow', self.dialog.message)

    def test_empty_finish(self):
        self.updates.finish()
        self.assertEqual(sum(self.dialog.sets.values()), 0)
