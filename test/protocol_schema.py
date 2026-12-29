"""Validation against the protocol's JSON Schemas, vendored from WizLib under
test/schemas/protocol/v1 (see the README there)."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


SCHEMA_DIR = Path(__file__).parent / 'schemas' / 'protocol' / 'v1'
BASE = 'https://wizlib.steamwiz.io/protocol/v1/'


def _registry():
    resources = []
    for path in sorted(SCHEMA_DIR.glob('*.json')):
        contents = json.loads(path.read_text(encoding='utf-8'))
        resources.append((contents['$id'], Resource.from_contents(contents)))
    return Registry().with_resources(resources)


REGISTRY = _registry()


def validator(name):
    """A validator for the schema file ``name``, such as
    ``response.json``, resolved through the vendored schemas."""
    return Draft202012Validator({'$ref': BASE + name}, registry=REGISTRY)


REQUEST = validator('request.json')
RESPONSE = validator('response.json')
DESCRIBE_RESULT = validator('describe-result.json')
OUTCOMES = {'ok': validator('outcome-ok.json'),
            'needs': validator('outcome-needs.json')}


def validate_request(message):
    REQUEST.validate(message)


def validate_response(message, method):
    """Validate a response (parsed JSON) to a request with ``method``: the
    whole envelope against response.json, and a result against the schema
    for the method (describe-result.json, or outcome-ok.json or
    outcome-needs.json for run)."""
    RESPONSE.validate(message)
    if 'result' not in message:
        return
    result = message['result']
    if method == 'describe':
        DESCRIBE_RESULT.validate(result)
    elif method == 'run':
        OUTCOMES[result['outcome']].validate(result)
