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
