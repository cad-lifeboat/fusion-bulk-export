"""Measure gaps in Fusion's main-thread custom event delivery during one export."""
import os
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


# The watcher reads only Python facts. Never retain a document or a private name here.
CALL_LIMIT_SECONDS = 15 * 60
_active_call = None
_output = None
_published = None


def call(kind, function, *args, **kwargs):
    global _active_call
    previous = _active_call
    _active_call = (kind, time.monotonic())
    try:
        return function(*args, **kwargs)
    finally:
        _active_call = previous


def snapshot():
    active = _active_call
    if active is None:
        return {}
    seconds = max(0, int(time.monotonic() - active[1]))
    return dict(kind=active[0], seconds=seconds) if seconds >= CALL_LIMIT_SECONDS else {}


def watch_output(output):
    global _output, _published
    _output = output
    _published = None


def publish():
    global _published
    facts = snapshot()
    if _output is not None and facts != (_published or {}):
        # The file exists only while one call is slow, so a finished export leaves none behind.
        # Reuse the atomic writer; the watcher never reads Fusion objects.
        from .core import atomic_write
        record = _output / 'fusion-busy.json'
        try:
            if facts:
                atomic_write(record, dict(pid=os.getpid(), **facts))
            elif record.exists():
                record.unlink()
            _published = facts
        except OSError:
            pass  # An unreachable output must not stop the agent heartbeat.
    return facts
