"""Check Python sources without importing Fusion or third-party packages.

Lexical checks are deliberately not control-flow analysis: assignments in another
branch count as definitions. Underscore-prefixed locals are intentional discards.
"""
import ast
import builtins
from pathlib import Path
import symtable
import sys


ROOT = Path(__file__).resolve().parents[1]


def check_source(source, filename='<source>'):
    """Return (line, rule, detail) diagnostics for a Python module."""
    findings = []
    try:
        tree = ast.parse(source, filename)
        symbols = symtable.symtable(source, filename, 'exec')
    except SyntaxError as exc:
        return [(exc.lineno or 1, 'syntax', exc.msg)]

    def report(node, rule, detail):
        findings.append((node.lineno, rule, detail))

    for node in ast.walk(tree):
        if ('FusionBulkExport' in Path(filename).parts
                and isinstance(node, ast.Attribute) and node.attr == 'windll'
                and isinstance(node.value, ast.Name) and node.value.id == 'ctypes'):
            report(node, 'shared-windll', 'use a private ctypes.WinDLL instance')
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            report(node, 'bare-except', 'specify an exception type')
        if isinstance(node, ast.JoinedStr) and not any(
                isinstance(value, ast.FormattedValue) for value in node.values):
            report(node, 'empty-f-string', 'no placeholders')
        if isinstance(node, (ast.Module, ast.ClassDef)):
            seen = set()
            # Include conditional definitions in the same namespace, but do not
            # descend into functions or classes, which introduce namespaces.
            def definitions(body):
                for item in body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        yield item
                    else:
                        for _field, value in ast.iter_fields(item):
                            if isinstance(value, list):
                                yield from definitions([v for v in value if isinstance(v, ast.stmt)])
            for definition in definitions(node.body):
                if definition.name in seen:
                    # Property setters intentionally share the getter's name.
                    if not any(isinstance(d, ast.Attribute) and d.attr in ('setter', 'deleter')
                               for d in definition.decorator_list):
                        report(definition, 'duplicate-definition', definition.name)
                seen.add(definition.name)

    tables = []
    def collect(table):
        tables.append(table)
        for child in table.get_children():
            collect(child)
    collect(symbols)
    global_uses = {s.get_name() for table in tables for s in table.get_symbols()
                   if s.is_global() and s.is_referenced()}
    free_uses = {s.get_name() for table in tables for s in table.get_symbols() if s.is_free()}
    defined = {s.get_name() for s in symbols.get_symbols()
               if s.is_assigned() or s.is_imported() or s.is_namespace()}
    allowed = set(dir(builtins)) | {'__file__', '__name__', '__package__', '__doc__',
                                   '__spec__', '__loader__', '__builtins__', '__path__'}
    loads = {node.id: node for node in ast.walk(tree)
             if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    for name in sorted(global_uses - defined - allowed):
        if name in loads:
            report(loads[name], 'undefined-name', name)
    scopes = {(node.name, node.lineno): node for node in ast.walk(tree)
              if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    intentional_imports = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if '# noqa: F401' in source.splitlines()[node.lineno - 1]:
                intentional_imports.update(alias.asname or alias.name.split('.')[0]
                                           for alias in node.names)
    for table in tables:
        scope = tree if table is symbols else scopes.get((table.get_name(), table.get_lineno()))
        scope_loads = {node.id for node in ast.walk(scope) if isinstance(node, ast.Name)
                       and isinstance(node.ctx, (ast.Load, ast.Del))} if scope is not None else set()
        # Where each name is first bound in this scope, so findings point at that line.
        bound = {}
        for node in (ast.walk(scope) if scope is not None else ()):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    bound.setdefault(alias.asname or alias.name.split('.')[0], node.lineno)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                bound.setdefault(node.id, node.lineno)
        for symbol in table.get_symbols():
            name = symbol.get_name()
            used = symbol.is_referenced() or name in free_uses or name in scope_loads
            if table is symbols:
                used = used or name in global_uses
            if name.startswith('_') or used:
                continue
            rule = None
            if symbol.is_imported() and name not in intentional_imports:
                rule = 'unused-import'
            elif (table.get_type() == 'function' and symbol.is_local()
                  and symbol.is_assigned() and not symbol.is_parameter()
                  and not symbol.is_namespace()):
                rule = 'unused-local'
            if rule:
                findings.append((bound.get(name) or table.get_lineno() or 1, rule, name))
    return sorted(findings)


def check_paths(paths):
    """Scan paths in stable order, excluding the simulated API implementation."""
    findings = []
    for path in sorted(set(p for root in paths for p in
                           (root.rglob('*.py') if root.is_dir() else [root]))):
        if 'fake_adsk' in path.parts:
            continue
        for line, rule, detail in check_source(path.read_text(encoding='utf-8-sig'), str(path)):
            findings.append((path, line, rule, detail))
    return findings


def main():
    paths = [Path(arg) for arg in sys.argv[1:]] or [
        ROOT / name for name in ('FusionBulkExport', 'scripts', 'tests')]
    findings = check_paths(paths)
    for path, line, rule, detail in findings:
        print('{}:{}: {}: {}'.format(path.relative_to(ROOT) if path.is_relative_to(ROOT)
                                     else path, line, rule, detail))
    return bool(findings)


if __name__ == '__main__':
    sys.exit(main())
