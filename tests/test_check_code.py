"""Regression examples for each check, without importing the checked code."""
from pathlib import Path
import tempfile
import unittest

from scripts.check_code import ROOT, check_paths, check_source


class CodeChecks(unittest.TestCase):
    def assert_repaired(self, broken, repaired, rule):
        self.assertIn(rule, [finding[1] for finding in check_source(broken)])
        self.assertEqual(check_source(repaired), [])

    def test_shared_windows_loader_in_addin(self):
        source = 'import ctypes\nctypes.windll.kernel32.SomeCall()\n'
        findings = check_source(source, 'FusionBulkExport/example.py')
        self.assertEqual([item[1] for item in findings], ['shared-windll'])
        self.assertEqual(check_source(source, 'scripts/example.py'), [])
        self.assertEqual(check_source(
            'import ctypes\nctypes.WinDLL("kernel32")\n',
            'FusionBulkExport/example.py'), [])
        self.assertEqual(check_source(
            '# ctypes.windll is shared\n', 'FusionBulkExport/example.py'), [])

    def test_unused_import(self):
        self.assert_repaired('import os\n', 'import os\nprint(os.name)\n', 'unused-import')

    def test_findings_point_at_the_binding_line(self):
        source = 'import os\nimport json\n\ndef f():\n    x = 1\n    y = 2\n    return y\n\nprint(os)\n'
        self.assertEqual(check_source(source), [(2, 'unused-import', 'json'), (5, 'unused-local', 'x')])

    def test_undefined_name(self):
        self.assert_repaired('def run():\n    return missing\n',
                             'missing = 1\ndef run():\n    return missing\n', 'undefined-name')

    def test_unused_local(self):
        self.assert_repaired('def run():\n    unused = work()\nwork = print\n',
                             'def run():\n    work()\nwork = print\n', 'unused-local')

    def test_duplicate_module_function(self):
        self.assert_repaired('def run(): pass\ndef run(): pass\n',
                             'def run(): pass\ndef other(): pass\n', 'duplicate-definition')

    def test_duplicate_test_method(self):
        self.assert_repaired('class Tests:\n    def test_one(self): pass\n    def test_one(self): pass\n',
                             'class Tests:\n    def test_one(self): pass\n    def test_two(self): pass\n',
                             'duplicate-definition')

    def test_bare_except(self):
        self.assert_repaired('try: pass\nexcept: pass\n',
                             'try: pass\nexcept Exception: pass\n', 'bare-except')

    def test_empty_f_string(self):
        self.assert_repaired('print(f"plain")\n', 'print("plain")\n', 'empty-f-string')

    def test_lexical_bindings(self):
        self.assertEqual(check_source('''import os
value = 1
def outer(argument):
    captured = value
    def inner():
        return captured
    return [inner() + argument for _ in range(2)]
class Example:
    @property
    def name(self): return os.name
    @name.setter
    def name(self, value): pass
'''), [])

    def test_intentional_discards_and_side_effect_import(self):
        self.assertEqual(check_source('''import os  # noqa: F401
def run():
    _ignored = 1
    temporary = 2
    del temporary
'''), [])

    def test_syntax_error(self):
        self.assertEqual(check_source('def broken(')[0][1], 'syntax')

    def test_fake_api_is_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = root / 'fake_adsk'
            fake.mkdir()
            (fake / '__init__.py').write_text('print(missing)\n')
            (root / 'real.py').write_text('print(missing)\n')
            findings = check_paths([root])
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0][0].name, 'real.py')

    def test_repository_has_no_findings(self):
        self.assertEqual(check_paths([ROOT / name for name in
                                     ('FusionBulkExport', 'scripts', 'tests')]), [])
