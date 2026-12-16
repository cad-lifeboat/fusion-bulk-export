"""Keep the agent guide and README aligned with the launcher's CLI."""
import argparse
import ast
from pathlib import Path
import re
import unittest

from scripts import autorun


ROOT = Path(__file__).resolve().parents[1]


def parsers(parser):
    yield parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from parsers(child)


def return_codes(source):
    """Read numeric returns and exits, resolving named integer constants too.

    Search syntax rather than prose so the help text cannot satisfy this guard.
    This checks that a code exists, not reachability of every exit path.
    """
    tree = ast.parse(source)
    constants = {node.targets[0].id: node.value.value
                 for node in tree.body if isinstance(node, ast.Assign)
                 and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                 and isinstance(node.value, ast.Constant) and type(node.value.value) is int}
    codes = set()
    for node in ast.walk(tree):
        values = []
        if isinstance(node, ast.Return) and node.value is not None:
            values.append(node.value)
        if isinstance(node, ast.Call) and (
                isinstance(node.func, ast.Name) and node.func.id == 'SystemExit'
                or isinstance(node.func, ast.Attribute) and node.func.attr == 'exit'
                and isinstance(node.func.value, ast.Name) and node.func.value.id == 'sys'):
            values.extend(node.args)
        for value in values:
            # Include either result of a conditional return.
            branches = (value.body, value.orelse) if isinstance(value, ast.IfExp) else (value,)
            for branch in branches:
                if isinstance(branch, ast.Constant) and type(branch.value) is int:
                    codes.add(branch.value)
                elif isinstance(branch, ast.Name) and branch.id in constants:
                    codes.add(constants[branch.id])
    return codes


class DocCliTests(unittest.TestCase):
    def test_documented_commands_and_flags(self):
        parser = autorun.build_parser()
        commands = {name for action in parser._actions
                    if isinstance(action, argparse._SubParsersAction)
                    for name in action.choices}
        flags = {flag for child in parsers(parser) for action in child._actions
                 for flag in action.option_strings}
        for filename in ('AGENTS.md', 'README.md'):
            text = (ROOT / filename).read_text(encoding='utf-8')
            mentioned = set(re.findall(r'\bautorun\.py\s+([a-z][a-z-]*)', text))
            with self.subTest(document=filename, kind='commands'):
                self.assertTrue(mentioned, 'No CLI commands found')
                self.assertFalse(mentioned - commands, mentioned - commands)
            # These inline commands belong to Python and the installer, not autorun.
            text = re.sub(r'`(?:python3|py) (?:--version|scripts/install\.py[^`]*)`', '', text)
            mentioned = set(re.findall(r'(?<![\w-])--[a-z][a-z0-9-]*', text))
            with self.subTest(document=filename, kind='flags'):
                self.assertTrue(mentioned, 'No CLI flags found')
                self.assertFalse(mentioned - flags, mentioned - flags)

    def test_documented_exit_codes(self):
        text = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        section = text.split('- **Exit status**', 1)[1].split('\n- ', 1)[0]
        codes = {int(code) for code in re.findall(r'(?:[:;]\s*)(\d+)\b', section)}
        self.assertTrue(codes, 'No exit codes found')
        actual = return_codes((ROOT / 'scripts/autorun.py').read_text(encoding='utf-8'))
        self.assertFalse(codes - actual, codes - actual)

    def test_return_code_scan_ignores_help_and_unreturned_constants(self):
        source = '''
HELP = "Exit status: 99"
UNUSED = 98
STOP = 75
def main():
    if stopped:
        return STOP
    return 0 if success else 1
sys.exit(130)
raise SystemExit(77)
'''
        self.assertEqual(return_codes(source), {0, 1, 75, 77, 130})

    def test_documented_tool_library_only_conflicts(self):
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        sentence = text.split('it cannot be combined with ', 1)[1].split(').', 1)[0]
        tree = ast.parse((ROOT / 'scripts/autorun.py').read_text(encoding='utf-8'))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        guard = next(n for n in ast.walk(main) if isinstance(n, ast.If)
                     and 'tool_libraries_only' in ast.unparse(n.test))
        conflicts = {n.value for n in ast.walk(guard) if isinstance(n, ast.Constant)
                     and isinstance(n.value, str) and re.fullmatch(r'--[a-z0-9-]+', n.value)}
        self.assertEqual(set(re.findall(r'--[a-z0-9-]+', sentence)), conflicts)

    def test_job_request_fields_are_documented(self):
        source = (ROOT / 'FusionBulkExport/fusion_bulk_export/jobs.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        fields = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'FIELDS' for t in n.targets))
        text = (ROOT / 'docs/job-protocol.md').read_text(encoding='utf-8')
        section = text.split('### The job file', 1)[1].split('### Claiming', 1)[0]
        documented = set(re.findall(r'^\| `([a-z_0-9]+)` \|', section, re.M))
        self.assertTrue(set(fields) <= documented, set(fields) - documented)
