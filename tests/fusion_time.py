"""Isolated virtual time for tests of Fusion's asynchronous export loops."""
import time
from unittest.mock import patch


class FusionTime:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        # A poll advances even when a test overrides sleep to simulate an event.
        self.now += 0.1
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def __getattr__(self, name):
        return getattr(time, name)


def use_virtual_time(test):
    """Patch only Fusion's time reference; runner and other clocks stay real."""
    from fusion_bulk_export import fusion
    clock = FusionTime()
    replacement = patch.object(fusion, 'time', clock)
    replacement.start()
    test.addCleanup(replacement.stop)
    return clock
