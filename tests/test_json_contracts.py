"""Cross-file writer contracts, exercised through the existing fake Fusion fixtures."""
import json
import unittest

from tests.json_contracts import ROOT, collect
from tests.test_manifest_schema import validate
from tests.status_schema import validate as validate_status


class JsonContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = collect()

    def check_contract(self, name, filename):
        schema = json.loads((ROOT / 'docs' / filename).read_text(encoding='utf-8'))
        values = self.samples[name]
        self.assertTrue(values, 'No writer output collected')
        for value in values:
            if name == 'manifest':
                # Resuming preserves historical runs verbatim, even incomplete old records.
                value = dict(value, runs=[r for r in value['runs'] if 'started' in r])
            validate(value, schema, schema)
        written = set().union(*(set(value) for value in values))
        self.assertEqual(written, set(schema['properties']),
                         'Documented top-level fields need a writer fixture')

    def test_status_json(self):
        for value in self.samples['status']:
            validate_status(value)
        self.check_contract('status', 'status-json.schema.json')

    def test_status_nested_keys_are_documented_and_written(self):
        from tests.status_schema import SCHEMA
        for key in ('counts', 'moved', 'removed', 'tool_libraries', 'memory', 'groups'):
            props = SCHEMA['properties'][key]
            if 'properties' not in props:
                continue
            with self.subTest(key=key):
                written = set()
                for value in self.samples['status']:
                    written |= set(value.get(key) or {})
                self.assertLessEqual(written, set(props['properties']), 'Written but not documented')
                if key == 'counts':
                    self.assertTrue({'moved', 'renamed'} <= written, 'Needs a moves fixture')
                    self.assertTrue(any(v.get('move_errors') for v in self.samples['status']))

    def test_status_and_check_docs_link_each_other(self):
        status = (ROOT / "docs" / "status-json.md").read_text(encoding="utf-8")
        check = (ROOT / "docs" / "check-json.md").read_text(encoding="utf-8")
        self.assertIn("(check-json.md)", status)
        self.assertIn("(status-json.md)", check)
        self.assertIn("## Which one to use", status)
        self.assertIn("## Which one to use", check)

    def test_job_status_json(self):
        self.check_contract('job-status', 'job-status.schema.json')

    def test_agent_json(self):
        self.check_contract('agent', 'agent.schema.json')

    def test_manifest_json(self):
        self.check_contract('manifest', 'manifest-schema.json')

    def test_autorun_result_json(self):
        self.check_contract('autorun-result', 'autorun-result.schema.json')
