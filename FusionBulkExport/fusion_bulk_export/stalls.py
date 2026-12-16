"""Measure gaps in Fusion's main-thread custom event delivery during one export."""
import threading
import time
import uuid


class StallMeter:
    def __init__(self, app, clock=time.monotonic, interval=0.5):
        if interval <= 0:
            raise ValueError('interval must be positive')
        self.app, self.clock, self.interval = app, clock, interval
        self.name = 'FusionBulkExport.stalls.' + uuid.uuid4().hex
        self.done = threading.Event()
        self.thread = None
        self.event = None
        self.last = None
        self.maximum = 0.0
        self.count = 0

    def tick(self):
        if self.done.is_set():
            return
        now = self.clock()
        if self.last is not None:
            gap = max(0.0, now - self.last)
            self.maximum = max(self.maximum, gap)
            self.count += int(gap > 5.0)
        self.last = now

    def _fire(self):
        while not self.done.wait(self.interval):
            try:
                self.app.fireCustomEvent(self.name)
            except Exception:
                return  # Fusion may be shutting down; cleanup stays on the main thread

    def __enter__(self):
        import adsk.core
        meter = self

        class Handler(adsk.core.CustomEventHandler):
            def notify(self, args):
                meter.tick()

        self.handler = Handler()
        try:
            self.event = self.app.registerCustomEvent(self.name)
            self.event.add(self.handler)
            self.last = self.clock()
            self.thread = threading.Thread(target=self._fire, daemon=True)
            self.thread.start()
        except BaseException:
            self.stop()
            raise
        return self

    def stop(self):
        if self.done.is_set():
            return
        # Include the final gap even when Fusion has not drained its pending event yet.
        if self.last is not None:
            self.tick()
        self.done.set()
        try:
            if self.thread is not None and self.thread.ident is not None:
                self.thread.join(timeout=1)  # event delivery may be stuck inside Fusion: wait briefly, never forever
        finally:
            if self.event is not None:
                self.app.unregisterCustomEvent(self.name)
                self.event = None

    def __exit__(self, *args):
        self.stop()
