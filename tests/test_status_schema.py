"""The status schema rejects private text, unknown keys, and invalid flags."""
from pathlib import Path
import re
import unittest

from tests.status_schema import SCHEMA, validate


class StatusSchemaTests(unittest.TestCase):
    def test_schema_dialect(self):
        self.assertEqual(SCHEMA['$schema'], 'https://json-schema.org/draft/2020-12/schema')
        prose = (Path(__file__).resolve().parents[1] / 'docs/status-json.md').read_text(encoding='utf-8')
        for key in SCHEMA['properties']:
            self.assertRegex(prose, r'\b' + re.escape(key) + r'\b')

    def test_rejects_invalid_output(self):
        base = dict(stop_requested=0, report_available=1)
        for extra in (dict(name='private'), dict(bytes='private'), dict(step=True),
                      dict(step=2), dict(counts=dict(exported='private')),
                      dict(groups=dict(private={})), dict(memory=dict(private=1)),
                      dict(bytes=float('nan')), dict(bytes=[]),
                      dict(current_step=dict(code=10, seconds=0)),
                      dict(current_step=dict(code=3, seconds=-1)),
                      dict(current_step=dict(code=3, seconds=1, name='private'))):
            with self.subTest(fields=list(extra)):
                with self.assertRaises(AssertionError):
                    validate(dict(base, **extra))
        with self.assertRaises(AssertionError):
            validate({})

    def test_optional_facts(self):
        validate(dict(stop_requested=0, report_available=0))
        validate(dict(stop_requested=1, report_available=1, counts={},
                      timing=dict(designs=2, total_seconds=1.5,
                                  seconds_per_step=dict(open=0.5)), step=0, archive=1))


class StatusStateTests(unittest.TestCase):
    """Exercise the CLI, including unsuccessful reads, rather than summary alone."""

    def test_states(self):
        import contextlib
        import io
        import json
        import tempfile
        import time
        from unittest.mock import patch
        from tests.test_launcher import launcher, _original_summary

        marker = 'PRIVATE_STATUS_MARKER'
        reasons = tuple(SCHEMA['properties']['stop_reason']['properties']) + (marker,)
        states = ('never', 'running', 'finished', 'crashed', 'damaged', 'inventory') + reasons
        for state in states:
            with self.subTest(state=state), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                run = dict(counts=dict(exported=2, failed=0), errors=[marker],
                           found=2, bytes=12, step=True, archive=True)
                if state in reasons:
                    run.update(stopped_code=state, stopped_reason=marker)
                if state not in ('never', 'inventory', 'damaged'):
                    entry = dict(name=marker, hub=marker, project=marker,
                                 status='done', files=[], kind='design')
                    (root / 'manifest.json').write_text(json.dumps(dict(entries=[entry], runs=[run])))
                if state == 'finished' or state in reasons:
                    (root / 'autorun-result.json').write_text(json.dumps(run))
                if state == 'inventory':
                    (root / 'inventory.json').write_text(json.dumps(dict(name=marker)))
                if state == 'damaged':
                    (root / 'manifest.json').write_text('{')
                lock = launcher.package_module('lock').FolderLock(root)
                if state == 'running':
                    lock.acquire()
                    (root / 'progress.json').write_text(json.dumps(dict(
                        step='open', started=time.time(), name=marker)))
                if state == 'crashed':
                    (root / 'export.lock').write_text(json.dumps(dict(
                        pid=99999999, started=1, name=marker)))
                stdout, stderr = io.StringIO(), io.StringIO()
                try:
                    with patch.object(launcher, 'summary', _original_summary), \
                            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        code = launcher.main(['status', str(root), '--json'])
                finally:
                    if state == 'running':
                        lock.release()
                value = json.loads(stdout.getvalue())  # Rejects extra objects or warning text.
                validate(value)
                self.assertNotIn(marker, stdout.getvalue())
                self.assertEqual(code, 1 if state == 'damaged' else 0)
                if state == 'damaged':
                    self.assertTrue(stderr.getvalue())
                if state in ('never', 'inventory'):
                    self.assertEqual(value, dict(stop_requested=0, report_available=0))
                if state == 'running':
                    self.assertEqual(value['current_step']['code'], 3)
                if state in reasons:
                    self.assertEqual(value['stopped'], 1)
                    self.assertEqual(value['stop_reason'], {key: int(key == state) for key in reasons[:-1]})

    def test_invalid_run_numbers_are_omitted(self):
        from tests.test_launcher import launcher
        facts = {}
        launcher.status_run_facts(dict(counts=dict(exported=-1, failed=float('nan')),
                                       memory=dict(last_rss=float('inf')), bytes=-2), facts)
        validate(dict(stop_requested=0, report_available=0, **facts))
        self.assertEqual(facts['counts'], {})
        self.assertNotIn('bytes', facts)

    def test_every_numeric_schema_field_rejects_negative_values(self):
        def walk(schema):
            if schema['type'] == 'object':
                for child in schema['properties'].values():
                    walk(child)
            else:
                with self.assertRaises(AssertionError):
                    validate(-1, schema)
        walk(SCHEMA)

    def test_short_busy_update_is_not_a_prolonged_call(self):
        import json
        import tempfile
        from tests.test_launcher import _original_summary
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for seconds in (-1, 899, 900):
                with self.subTest(seconds=seconds):
                    (root / 'fusion-busy.json').write_text(json.dumps(
                        dict(kind='open', seconds=seconds, name='PRIVATE_STATUS_MARKER')))
                    facts = {}
                    _original_summary(root, facts)
                    validate(facts)
                    self.assertEqual('fusion_call_seconds' in facts, seconds == 900)
