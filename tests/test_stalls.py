"""Main-thread pauses measured with queued fake Fusion custom events."""
from types import SimpleNamespace as NS
import unittest
from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export.stalls import StallMeter


class Stalls(unittest.TestCase):
    def meter(self):
        events = fake.CustomEvents()
        app = NS(registerCustomEvent=events.register, fireCustomEvent=events.fire,
                 unregisterCustomEvent=events.unregister)
        now = [0.0]
        return StallMeter(app, clock=lambda: now[0], interval=100), events, now

    def test_queued_gap_and_boundaries(self):
        meter, events, now = self.meter()
        with meter:
            now[0] = 5.0
            events.fire(meter.name)
            events.pump()
            self.assertEqual(meter.count, 0)
            now[0] = 11.5
            events.fire(meter.name)
            events.fire(meter.name)
            events.pump()
            self.assertEqual(meter.count, 1)
            now[0] = 19.0
        self.assertEqual(meter.maximum, 7.5)
        self.assertEqual(meter.count, 2)
        self.assertFalse(meter.thread.is_alive())
        self.assertFalse(events.events)
        meter.stop()
        self.assertEqual(meter.count, 2)

    def test_exception_cleanup_and_late_event(self):
        meter, events, now = self.meter()
        with self.assertRaises(RuntimeError):
            with meter:
                events.fire(meter.name)
                raise RuntimeError('cancel')
        events.pump()
        now[0] = 50
        meter.handler.notify(None)
        self.assertEqual(meter.maximum, 0)
        self.assertFalse(meter.thread.is_alive())
        self.assertFalse(events.events)

    def test_background_fires(self):
        meter, events, now = self.meter()
        import threading
        fired = threading.Event()
        original = meter.app.fireCustomEvent

        def fire(name):
            original(name)
            fired.set()

        meter.app.fireCustomEvent = fire
        meter.interval = 0.001
        with meter:
            self.assertTrue(fired.wait(1))
            now[0] = 6
            events.pump()
        self.assertEqual(meter.count, 1)
        self.assertFalse(meter.thread.is_alive())
