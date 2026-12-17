#!/usr/bin/env python3
"""Run the unittest suite and print its 25 slowest tests, including failures."""
import argparse
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class TimedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timings = []
        self.fixture_timings = []

    def startTest(self, test):
        super().startTest(test)
        self.started = time.perf_counter()

    def stopTest(self, test):
        self.timings.append((time.perf_counter() - self.started, test.id()))
        super().stopTest(test)


class TimedSuite(unittest.TestSuite):
    def _handleClassSetUp(self, test, result):
        # unittest runs class fixtures outside startTest/stopTest. Keep expensive
        # shared setup visible rather than charging it to the first test.
        changed = test.__class__ != getattr(result, '_previousTestClass', None)
        began = time.perf_counter()
        try:
            super()._handleClassSetUp(test, result)
        finally:
            if changed:
                result.fixture_timings.append((time.perf_counter() - began,
                                              unittest.util.strclass(test.__class__)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tests', nargs='*', help='optional unittest test names')
    parser.add_argument('--real-fusion-time', action='store_true',
                        help='disable the virtual Fusion clock for a timing baseline')
    args = parser.parse_args()
    began = time.perf_counter()
    loader = unittest.TestLoader()
    loader.suiteClass = TimedSuite
    suite = (loader.loadTestsFromNames(args.tests) if args.tests else
             loader.discover(str(ROOT / 'tests'), top_level_dir=str(ROOT)))
    if args.real_fusion_time:
        with patch('tests.fusion_time.use_virtual_time', lambda test: None):
            result = unittest.TextTestRunner(resultclass=TimedResult).run(suite)
    else:
        result = unittest.TextTestRunner(resultclass=TimedResult).run(suite)
    print('Total: %.3f s (%d tests)' % (time.perf_counter() - began, result.testsRun))
    print('25 slowest tests (including setup and cleanup):')
    for seconds, name in sorted(result.timings, reverse=True)[:25]:
        print('%9.3f s  %s' % (seconds, name))
    print('5 slowest class setups:')
    for seconds, name in sorted(result.fixture_timings, reverse=True)[:5]:
        print('%9.3f s  %s.setUpClass' % (seconds, name))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
