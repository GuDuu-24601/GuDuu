# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import pytest
from sqlalchemy import select
from guduu_node_org.workspace_ai_settings import WorkspaceAISettings
from guduu_node_org.schema import workspace_ai_settings
from guduu_node_org.service import OrgError
from test_workspace import linked


@pytest.fixture
def ai(linked):
    a = linked[0]
    before = a.inspect('test-token', linked[5])
    a.inspect('test-token', linked[5], prepare=True, fingerprint=before['fingerprint'])
    from types import SimpleNamespace
    catalog = SimpleNamespace(read=lambda: dict(catalog_available=True, platform_models=[dict(id='platform-a',name='Platform A')], platform_default='platform-a'))
    return WorkspaceAISettings(a, b'k' * 32, catalog), linked


def save(ai, revision='', mode='custom', endpoint='https://model.example/v1', model='model-a', key='fixture-api-secret'):
    s, linked = ai
    return s.save('test-token', linked[5], revision, mode, endpoint, model, key)


def test_settings_roundtrip_key_rotation_and_clear(ai):
    s, l = ai
    assert s.read('test-token', l[5])['mode'] == 'disabled'
    first = save(ai)
    assert first['has_key'] and 'fixture-api-secret' not in json.dumps(first)
    assert s.read('test-token', l[5]) == first
    with s.service.engine.connect() as conn:
        row = conn.execute(select(workspace_ai_settings)).mappings().one()
    assert 'fixture-api-secret' not in str(row)
    import base64
    packed = base64.b64decode(row['secret'])
    aad = json.dumps([s.service.namespace, s.verifier.server_name, l[5], first['endpoint']]).encode()
    assert s.cipher.decrypt(packed[:12], packed[12:], aad) == b'fixture-api-secret'
    second = save(ai, first['revision'], key='', model='model-b')
    with pytest.raises(OrgError, match='AI_SETTINGS_KEY_REQUIRED'):
        save(ai, second['revision'], endpoint='https://different.example/v1', key='')
    third = save(ai, second['revision'], 'platform', '', 'platform-a', '')
    assert not third['has_key'] and third['endpoint'] == ''
    with s.service.engine.connect() as conn:
        assert conn.execute(select(workspace_ai_settings.c.secret)).scalar_one() == ''
    with pytest.raises(OrgError, match='AI_SETTINGS_CHANGED'):
        save(ai, first['revision'])


def test_member_cannot_read_or_write(ai):
    s, l = ai
    l[2][0] = l[4](l[6][2].subject)
    with pytest.raises(OrgError, match='FORBIDDEN'): s.read('test-token', l[5])
    with pytest.raises(OrgError, match='FORBIDDEN'): save(ai)


@pytest.mark.parametrize('endpoint', ['http://model.example', 'https://user:secret@model.example', 'https://model.example/?key=secret', 'https://model.example/#x', 'https://model.example:bad', 'https://model.example/\n'])
def test_invalid_urls_never_saved(ai, endpoint):
    with pytest.raises(OrgError, match='AI_SETTINGS_INVALID'): save(ai, endpoint=endpoint)




def test_management_change_during_save_rolls_back(ai):
    s, linked = ai
    original = s._manager
    calls = [0]
    def changed(*args):
        actor = original(*args)
        calls[0] += 1
        if calls[0] == 3:
            return {**actor, 'fingerprint':'changed'}
        return actor
    s._manager = changed
    with pytest.raises(OrgError, match='AI_SETTINGS_CHANGED'): save(ai)
    with s.service.engine.connect() as conn:
        assert conn.execute(select(workspace_ai_settings)).first() is None




def test_unpublished_model_rejected_without_clearing_existing_key(ai):
    s,l=ai
    first=save(ai)
    with pytest.raises(OrgError,match='AI_SETTINGS_MODEL_UNAVAILABLE'):
        save(ai,first['revision'],'platform','','unknown','')
    s.catalog.read=lambda: dict(catalog_available=False,platform_models=[],platform_default='')
    with pytest.raises(OrgError,match='AI_SETTINGS_MODEL_UNAVAILABLE'):
        save(ai,first['revision'],'platform','','platform-a','')
    assert s.read('test-token',l[5])['has_key']
