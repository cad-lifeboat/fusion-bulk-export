"""Dependency-free validator for the keywords used by the status schema."""
import json
import math
from pathlib import Path


SCHEMA = json.loads((Path(__file__).resolve().parent.parent /
                     'docs/status-json.schema.json').read_text(encoding='utf-8'))


def validate(value, schema=SCHEMA):
    """Reject unknown schema keywords so added constraints cannot go unchecked."""
    assert not set(schema) - {
        '$schema', 'title', 'description', 'type', 'properties',
        'additionalProperties', 'required', 'enum', 'minimum',
    }, 'Unsupported schema keyword'
    kind = schema['type']
    if kind == 'object':
        assert isinstance(value, dict), 'Expected object'
        assert schema['additionalProperties'] is False
        assert set(schema.get('required', [])) <= set(value), 'Missing required field'
        assert set(value) <= set(schema['properties']), 'Unknown field'
        for key, item in value.items():
            validate(item, schema['properties'][key])
    elif kind in ('number', 'integer'):
        assert type(value) in (int, float), 'Expected JSON number'
        assert math.isfinite(value), 'Expected finite number'
        if kind == 'integer':
            assert int(value) == value, 'Expected integer'
    else:
        raise AssertionError('Unsupported schema type')
    if 'minimum' in schema:
        assert value >= schema['minimum'], 'Below minimum'
    if 'enum' in schema:
        assert value in schema['enum'], 'Unexpected enum value'
