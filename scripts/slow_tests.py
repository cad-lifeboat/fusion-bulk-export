#!/usr/bin/env python3
"""Run the unittest suite and print its 20 slowest tests, including failures."""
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

    def startTest(self, test):
        super().startTest(test)
        self.started = time.perf_counter()

    def stopTest(self, test):
        self.timings.append((time.perf_counter() - self.started, test.id()))
        super().stopTest(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tests', nargs='*', help='optional unittest test names')
    parser.add_argument('--real-fusion-time', action='store_true',
                        help='disable the virtual Fusion clock for a timing baseline')
    args = parser.parse_args()
    loader = unittest.defaultTestLoader
    suite = (loader.loadTestsFromNames(args.tests) if args.tests else
             loader.discover(str(ROOT / 'tests'), top_level_dir=str(ROOT)))
    began = time.perf_counter()
    if args.real_fusion_time:
        with patch('tests.fusion_time.use_virtual_time', lambda test: None):
            result = unittest.TextTestRunner(resultclass=TimedResult).run(suite)
    else:
        result = unittest.TextTestRunner(resultclass=TimedResult).run(suite)
    print('Total: %.3f s (%d tests)' % (time.perf_counter() - began, result.testsRun))
    print('20 slowest tests (including setup and cleanup):')
    for seconds, name in sorted(result.timings, reverse=True)[:20]:
        print('%9.3f s  %s' % (seconds, name))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
