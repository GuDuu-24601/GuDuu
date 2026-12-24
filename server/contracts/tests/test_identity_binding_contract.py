# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator

from guduu_contracts.identity_binding import binding_digest, binding_payload


@pytest.fixture
def intent():
    # Deliberately syntax-only address: the adapter must still verify checksum/control.
    return dict(protocol='guduu.identity.binding.v1', action='link',
                namespace='node-a', audience='identity.example',
                subject='guduu1' + 'q' * 38, external_system='external-identity',
                external_network='test-network', external_account='account-a',
                binding_id='binding-a', nonce='a' * 64, expected_revision=1,
                issued_at=1800000000, expires_at=1800000300)


def test_schema_and_portable_encoding(intent):
    schema = json.loads(files('guduu_contracts').joinpath('identity-binding.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    assert validator.is_valid(intent)
    expected = json.dumps(intent, sort_keys=True, separators=(',', ':')).encode()
    assert binding_payload(dict(reversed(list(intent.items())))) == expected
    assert binding_digest(intent) == hashlib.sha256(expected).hexdigest()
    for field in intent:
        omitted = {key: value for key, value in intent.items() if key != field}
        assert not validator.is_valid(omitted)
        with pytest.raises(ValueError):
            binding_payload(omitted)
    for claim in ({'verified': True}, {'actor': 'administrator'}, {'signature': 'unverified'}):
        assert not validator.is_valid(intent | claim)
        with pytest.raises(ValueError):
            binding_payload(intent | claim)


@pytest.mark.parametrize(('field', 'replacement'), [
    ('action', 'unlink'), ('namespace', 'node-b'), ('audience', 'other.example'),
    ('subject', 'guduu1' + 'p' * 38), ('external_system', 'another-system'),
    ('external_network', 'another-network'), ('external_account', 'account-b'),
    ('binding_id', 'binding-b'), ('expected_revision', 2), ('nonce', 'b' * 64),
    ('issued_at', 1800000001), ('expires_at', 1800000301),
])
def test_every_context_field_is_bound_to_digest(intent, field, replacement):
    assert binding_digest(intent | {field: replacement}) != binding_digest(intent)


@pytest.mark.parametrize(('field', 'replacement'), [
    ('protocol', 'guduu.execution.approval.v1'), ('action', 'recover-as-other-person'),
    ('namespace', ''), ('namespace', 'node\n'), ('audience', 'with space'),
    ('subject', 'account@email.example'), ('subject', 'GUDUU1' + 'q' * 38),
    ('external_account', 'x' * 257), ('external_network', '\ud800'),
    ('external_system', None), ('binding_id', []), ('nonce', 'a' * 63),
    ('nonce', 'A' * 64), ('expected_revision', True), ('expected_revision', -1),
    ('expected_revision', 1.0), ('issued_at', False), ('issued_at', 0),
    ('expires_at', 2**53), ('expires_at', 1800000000),
    ('expires_at', 1799999999), ('expires_at', 1800000601),
])
def test_malformed_or_ambiguous_intents_fail_closed(intent, field, replacement):
    with pytest.raises(ValueError):
        binding_payload(intent | {field: replacement})


def test_existing_revision_required_for_unlink_but_not_first_link(intent):
    assert binding_payload(intent | {'expected_revision': 0})
    with pytest.raises(ValueError):
        binding_payload(intent | {'action': 'unlink', 'expected_revision': 0})


def test_encoding_does_not_pretend_to_authenticate_or_consume_an_intent(intent):
    # No clock, identity directory, signature verifier or nonce store exists here.
    # Past intents encode identically; runtime acceptance is a separate responsibility.
    old = intent | {'issued_at': 1, 'expires_at': 601}
    assert json.loads(binding_payload(old)) == old
    with pytest.raises(ValueError):
        binding_payload([])
