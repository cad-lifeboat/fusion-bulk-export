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

class CallWatch(unittest.TestCase):
    def test_limit_nested_calls_and_exception_cleanup(self):
        from unittest.mock import patch
        from fusion_bulk_export import stalls
        with patch.object(stalls.time, 'monotonic') as clock:
            clock.return_value = 0
            def opening():
                clock.return_value = stalls.CALL_LIMIT_SECONDS
                self.assertEqual(stalls.snapshot(), dict(kind='open', seconds=900))
                def closing():
                    self.assertEqual(stalls.snapshot(), {})
                    raise ValueError('private name')
                with self.assertRaises(ValueError):
                    stalls.call('close', closing)
                self.assertEqual(stalls.snapshot()['kind'], 'open')
            stalls.call('open', opening)
            self.assertEqual(stalls.snapshot(), {})

    def test_publish_counts_only(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from fusion_bulk_export import stalls
        with tempfile.TemporaryDirectory() as temp:
            stalls.watch_output(Path(temp))
            try:
                with patch.object(stalls, 'snapshot', return_value=dict(kind='export', seconds=901)):
                    stalls.publish()
                self.assertEqual(json.loads((Path(temp) / 'fusion-busy.json').read_text(encoding='utf-8'))['kind'], 'export')
                stalls.publish()
                self.assertFalse((Path(temp) / 'fusion-busy.json').exists())  # gone once the call ends
            finally:
                stalls.watch_output(None)

    def test_reference_api_is_tracked_before_property_access(self):
        from unittest.mock import patch
        from fusion_bulk_export import stalls
        from fusion_bulk_export.fusion import FusionAdapter
        now = [0]
        class DataFile:
            id = 'test-id'
            @property
            def childReferences(inner):
                now[0] = 901
                self.assertEqual(stalls.snapshot(), dict(kind='references', seconds=901))
                return fake.Collection()
        with patch.object(stalls.time, 'monotonic', side_effect=lambda: now[0]):
            self.assertEqual(FusionAdapter(NS()).children(DataFile()), [])
        self.assertEqual(stalls.snapshot(), {})

    def test_status_reads_fresh_warning_and_ignores_stale_warning(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tests.test_launcher import launcher
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            record = output / 'fusion-busy.json'
            record.write_text(json.dumps(dict(kind='export', seconds=901)))
            facts = {}
            lines = launcher.summary(output, facts)
            self.assertEqual(facts['fusion_call_seconds'], 901)
            self.assertTrue(any('exporting a design for 15 minutes' in line for line in lines))
            stamp = record.stat().st_mtime
            for age, fresh in ((-3600, False), (-10, False), (-9, True),
                               (0, True), (29, True), (30, False), (3600, False)):
                with self.subTest(age=age), patch.object(launcher.time, 'time', return_value=stamp + age):
                    facts = {}
                    launcher.summary(output, facts)
                    self.assertEqual('fusion_call_seconds' in facts, fresh)
            real_stat = Path.stat

            def busy_unreadable(path, *args, **kwargs):
                # Only this file: Path.exists() calls stat() too before Python 3.14.
                if path.name == 'fusion-busy.json':
                    raise OSError('unreadable')
                return real_stat(path, *args, **kwargs)
            with patch.object(Path, 'stat', busy_unreadable):
                facts = {}
                launcher.summary(output, facts)
                self.assertNotIn('fusion_call_seconds', facts)
