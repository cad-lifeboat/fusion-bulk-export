"""Compare writer keys with both contracts without exercising conditional exports.

Follow the named entry dictionaries and their fact providers. Nested dictionaries are
intentionally excluded: these checks cover the immediate entry and run properties.
"""
import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'FusionBulkExport' / 'fusion_bulk_export'


def writer_keys(source, targets, providers=()):
    tree = ast.parse(source)
    constants = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value

    def values(node, bindings):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.Name):
            value = bindings.get(node.id, constants.get(node.id))
            if isinstance(value, str):
                return {value}
            if isinstance(value, set):
                return value
        if isinstance(node, ast.IfExp):
            return values(node.body, bindings) | values(node.orelse, bindings)
        raise AssertionError('Unresolved writer key at line %s' % node.lineno)

    def named(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return node.value.id + '.' + node.attr
        return None

    calls = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.setdefault(node.func.attr, []).append(node)
    keys = set()
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        bindings = {}
        # Literal loop keys include reference facts and preserved bundle fields.
        for node in ast.walk(scope):
            if isinstance(node, ast.For) and isinstance(node.iter, (ast.Tuple, ast.List)):
                if isinstance(node.target, ast.Name):
                    try:
                        bindings[node.target.id] = set().union(*(values(v, bindings) for v in node.iter.elts))
                    except AssertionError:
                        pass
                elif isinstance(node.target, ast.Tuple):
                    for i, target in enumerate(node.target.elts):
                        if isinstance(target, ast.Name) and all(isinstance(v, ast.Tuple) for v in node.iter.elts):
                            try:
                                bindings[target.id] = set().union(*(values(v.elts[i], bindings) for v in node.iter.elts))
                            except AssertionError:
                                pass
        # older_plan's action argument comes from its call sites.
        for call in calls.get(scope.name, []):
            for param, arg in zip(scope.args.args[1:], call.args):
                try:
                    bindings.setdefault(param.arg, set()).update(values(arg, {}))
                except AssertionError:
                    pass

        def dictionary(node):
            if isinstance(node, ast.Dict):
                for key in node.keys:
                    if key is not None:
                        keys.update(values(key, bindings))
            elif isinstance(node, ast.Call) and named(node.func) == 'dict':
                keys.update(k.arg for k in node.keywords if k.arg is not None)

        for node in ast.walk(scope):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and named(node.value) in targets:
                keys.update(values(node.slice, bindings))
            if isinstance(node, ast.Assign) and any(named(t) in targets for t in node.targets):
                dictionary(node.value)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and named(node.func.value) in targets:
                if node.func.attr == 'update':
                    keys.update(k.arg for k in node.keywords if k.arg is not None)
                    for arg in node.args:
                        dictionary(arg)
                elif node.func.attr == 'setdefault':
                    keys.update(values(node.args[0], bindings))
            if scope.name in providers:
                # These helpers return facts directly or alongside a destination path.
                if isinstance(node, (ast.Dict, ast.Call)):
                    dictionary(node)
    return keys


class ManifestDriftTests(unittest.TestCase):
    def test_scanner_distinguishes_writes_from_reads_and_nested_keys(self):
        source = """
def write():
    entry = {'initial': 1}
    entry['assigned'] = 2
    entry.update(updated=True)
    entry.setdefault('optional', {})['nested'] = 3
    entry['read_only']
    entry.pop('removed_only', None)
    for key in ('first', 'second'):
        entry[key] = True
"""
        self.assertEqual(writer_keys(source, {'entry'}),
                         {'initial', 'assigned', 'updated', 'optional', 'first', 'second'})

    def test_unresolved_dynamic_key_requires_scanner_support(self):
        with self.assertRaisesRegex(AssertionError, 'Unresolved writer key'):
            writer_keys("def write(key):\n    entry[key] = True", {'entry'})

    def test_writer_keys_match_both_contracts(self):
        core = (SOURCE / 'core.py').read_text(encoding='utf-8')
        entry = writer_keys(core, {'entry', 'facts', 'details', 'pending'})
        entry |= writer_keys((SOURCE / 'fusion.py').read_text(encoding='utf-8'),
                             {'self.details'}, {'visible_counts'})
        entry |= writer_keys((SOURCE / 'checks.py').read_text(encoding='utf-8'), {'facts'})
        entry |= writer_keys((SOURCE / 'f3z.py').read_text(encoding='utf-8'), {'entry'})
        entry |= writer_keys((SOURCE / 'hand.py').read_text(encoding='utf-8'), {'entry'})
        runs = writer_keys(core, {'self.run_info'})
        schema = json.loads((ROOT / 'docs/manifest-schema.json').read_text(encoding='utf-8'))
        markdown = (ROOT / 'docs/manifest-schema.md').read_text(encoding='utf-8')
        for name, written in (('entry', entry), ('run', runs)):
            with self.subTest(object=name):
                documented = set(schema['$defs'][name]['properties'])
                self.assertEqual(written, documented, 'JSON contract differs from writer')
                table = re.search(r'<!-- contract: ' + name + r' -->(.*?)<!-- /contract -->', markdown, re.S)
                self.assertIsNotNone(table)
                fields = set(re.findall(r'^\| `([^`]+)` \|', table.group(1), re.M))
                self.assertEqual(written, fields, 'Markdown contract differs from writer')
