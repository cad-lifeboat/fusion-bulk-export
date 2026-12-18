"""CI module selection preserves coverage outside the explicit exclusions."""
import unittest

from scripts.slow_tests import exclude_modules


class SelectionTests(unittest.TestCase):
    def test_nested_selection_keeps_other_modules(self):
        omitted = unittest.FunctionTestCase(lambda: None)
        kept = unittest.FunctionTestCase(lambda: None)
        omitted.__class__ = type('Omitted', (unittest.FunctionTestCase,),
                                 {'__module__': 'tests.test_export'})
        suite = unittest.TestSuite([unittest.TestSuite([omitted, kept])])
        selected = exclude_modules(suite, {'tests.test_export'})
        self.assertEqual(list(selected), [kept])

    def test_empty_exclusions_keep_discovery_errors(self):
        suite = unittest.TestLoader().loadTestsFromName('missing_ci_test_module')
        selected = exclude_modules(suite, {'tests.test_export'})
        self.assertEqual(selected.countTestCases(), 1)
        result = unittest.TestResult()
        selected.run(result)
        self.assertEqual(len(result.errors), 1)

    def test_full_suite_selection(self):
        test = unittest.FunctionTestCase(lambda: None)
        self.assertEqual(list(exclude_modules(unittest.TestSuite([test]), set())), [test])
