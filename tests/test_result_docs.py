"""Keep the autorun result's top-level writer fields documented without importing adsk."""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def result_keys(source):
    tree = ast.parse(source)
    functions = {node.name: node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef)}
    keys = set()

    def is_result(node):
        return (isinstance(node, ast.Attribute) and node.attr == 'result'
                and isinstance(node.value, ast.Name) and node.value.id in ('log', 'self'))

    def literal_keys(node, bindings):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.Name) and node.id in bindings:
            return bindings[node.id]
        raise AssertionError('Unresolved result key at line %s' % node.lineno)

    def dictionary(node, bindings):
        if isinstance(node, ast.Dict):
            return set().union(*(literal_keys(key, bindings) for key in node.keys))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == 'dict':
                found = {kw.arg for kw in node.keywords if kw.arg is not None}
                for arg in node.args:
                    found.update(dictionary(arg, bindings))
                for kw in node.keywords:
                    if kw.arg is None:
                        found.update(dictionary(kw.value, bindings))
                return found
            if node.func.id in functions:
                found = set()
                for child in ast.walk(functions[node.func.id]):
                    if isinstance(child, ast.Return) and child.value is not None:
                        found.update(dictionary(child.value, bindings))
                return found
        raise AssertionError('Unresolved result dictionary at line %s' % node.lineno)

    def visit(node, bindings):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            if (isinstance(node.iter, (ast.Tuple, ast.List))
                    and all(isinstance(item, ast.Constant) and isinstance(item.value, str)
                            for item in node.iter.elts)):
                bindings = dict(bindings)
                bindings[node.target.id] = set().union(
                    *(literal_keys(item, bindings) for item in node.iter.elts))
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if is_result(target):
                    keys.update(dictionary(node.value, bindings))
                elif isinstance(target, ast.Subscript) and is_result(target.value):
                    keys.update(literal_keys(target.slice, bindings))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and is_result(node.func.value) and node.func.attr == 'update'):
            keys.update(kw.arg for kw in node.keywords if kw.arg is not None)
            for arg in node.args:
                keys.update(dictionary(arg, bindings))
            for kw in node.keywords:
                if kw.arg is None:
                    keys.update(dictionary(kw.value, bindings))
        for child in ast.iter_child_nodes(node):
            visit(child, bindings)

    visit(tree, {})
    return keys


class ResultDocsTests(unittest.TestCase):
    def test_writer_fields_are_documented(self):
        package = ROOT / 'FusionBulkExport' / 'fusion_bulk_export'
        docs = (ROOT / 'docs' / 'job-protocol.md').read_text(encoding='utf-8')
        # Only the result section counts, not unrelated job options.
        docs = docs.split('## Autorun result fields\n', 1)[1].split('\n## ', 1)[0]
        documented = set(re.findall(r'`([a-z_][a-z_0-9]*)`', docs))
        written = set()
        # jobs.py currently delegates the result writer to autorun.run_settings.
        for name in ('autorun.py', 'jobs.py'):
            written.update(result_keys((package / name).read_text(encoding='utf-8')))
        self.assertIn('schema', written)
        self.assertFalse(written - documented,
                         'Undocumented autorun-result.json fields: %s' % sorted(written - documented))

    def test_write_forms(self):
        self.assertEqual(result_keys('''
def facts():
    return dict(open_documents=0)
self.result = dict(schema=1)
log.result['counts'] = {}
log.result['canceled'] = log.result['cancelled'] = False
log.result.update(busy=True, **{'reason': 'busy'})
log.result.update(facts())
for key in ('moved', 'removed'):
    log.result[key] = 0
log.result['timings']['total_seconds'] = 1
value = log.result['read_only']
'''), {'schema', 'counts', 'canceled', 'cancelled', 'busy', 'reason',
       'open_documents', 'moved', 'removed'})

    def test_unknown_dynamic_write_fails(self):
        for source in ("log.result[key] = 1", "log.result.update(unknown())"):
            with self.subTest(source=source), self.assertRaisesRegex(AssertionError, 'Unresolved result'):
                result_keys(source)
