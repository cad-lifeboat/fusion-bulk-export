#!/usr/bin/env python3
"""Run the unittest suite and print its 20 slowest tests, including failures."""
import argparse
from collections import defaultdict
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


def exclude_modules(suite, modules):
    """Keep discovery errors and every test outside the named modules."""
    selected = unittest.TestSuite()
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            selected.addTests(exclude_modules(test, modules))
        elif test.__class__.__module__ not in modules:
            selected.addTest(test)
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tests', nargs='*', help='optional unittest test names')
    parser.add_argument('--real-fusion-time', action='store_true',
                        help='disable the virtual Fusion clock for a timing baseline')
    parser.add_argument('--exclude-module', action='append', default=[],
                        help='omit a test module (repeatable, e.g. tests.test_export)')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args()
    loader = unittest.defaultTestLoader
    suite = (loader.loadTestsFromNames(args.tests) if args.tests else
             loader.discover(str(ROOT / 'tests'), top_level_dir=str(ROOT)))
    suite = exclude_modules(suite, set(args.exclude_module))
    began = time.perf_counter()
    runner = unittest.TextTestRunner(resultclass=TimedResult,
                                     verbosity=2 if args.verbose else 1)
    if args.real_fusion_time:
        with patch('tests.fusion_time.use_virtual_time', lambda test: None):
            result = runner.run(suite)
    else:
        result = runner.run(suite)
    print('Total: %.3f s (%d tests)' % (time.perf_counter() - began, result.testsRun))
    print('20 slowest tests (including setup and cleanup):')
    for seconds, name in sorted(result.timings, reverse=True)[:20]:
        print('%9.3f s  %s' % (seconds, name))
    modules = defaultdict(float)
    for seconds, name in result.timings:
        modules[name.rsplit('.', 2)[0]] += seconds
    print('Module totals (including setup and cleanup):')
    for name, seconds in sorted(modules.items(), key=lambda item: item[1], reverse=True):
        print('%9.3f s  %s' % (seconds, name))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
