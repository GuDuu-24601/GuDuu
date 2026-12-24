# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fresh-node activation requires the actual verified local operator."""
from uuid import uuid4
import json
import pytest
from guduu_node_identity.node_setup import NodeSetup,install,state
from guduu_node_identity.web import create_app
from guduu_editions import Capability,EditionAssembly
from test_admin_bootstrap import configure,EMAIL
from helpers import Harness


def setup():
    h=Harness(web_client_url='https://app.node.example');bootstrap,trust=configure(h)
    config=dict(node_id='eco-test',organization_id=str(uuid4()),deployment_kind='ecosystem',release_sha256='a'*64,product_name='GuDuu-MuuZI',logo_url='https://node.example/logo.png',federation_enabled=True)
    install(h.engine,config);n=NodeSetup(h.engine,config)
    edition=EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app=create_app(h.settings,h.engine,edition,h.clock,trust_management=trust,node_setup=n,mfa_enrollment=True)
    h.client=h.app.test_client();return h,n


def test_verified_operator_saves_suffix_and_confirms_once():
    h,n=setup()
    assert h.get('/node-admin/organization-setup').status_code==303
    assert h.get('/organizations').status_code==503
    h.login('ordinary@example.test')
    assert h.get('/node-admin/organization-setup').status_code==403
    h.client=h.app.test_client();h.login(EMAIL)
    csrf=h.csrf()
    response=h.post('/node-admin/organization-setup',data=dict(csrf=csrf,revision='0',action='save',name_suffix='MuuZI DAO',logo_url='https://node.example/new.png'))
    assert response.status_code==303
    assert n.read()['name']=='GuDuu-MuuZI DAO' and n.read()['status']=='configured'
    assert h.post('/node-admin/organization-setup',data=dict(csrf=csrf,revision='0',action='confirm')).status_code==409
    assert h.post('/node-admin/organization-setup',data=dict(csrf=csrf,revision='1',action='confirm')).status_code==303
    receipt=h.get('/node-admin/activation-receipt');assert receipt.status_code==200 and receipt.headers['Cache-Control']=='no-store'
    data=receipt.json;assert data['deployment_kind']=='ecosystem' and data['operator_subject']==n.read()['confirmed_by']
    assert h.post('/node-admin/organization-setup',data=dict(csrf=csrf,revision='1',action='confirm')).status_code==303
    assert h.get('/node-admin/activation-receipt').json==data
    assert NodeSetup(h.engine,n.config).read()['status']=='active'
    page=h.get('/node-admin/organization-setup').text
    assert 'href="https://app.node.example/login?continue=1"' in page
    assert 'href="/organizations"' not in page


def test_csrf_freshness_and_no_reinstallation():
    h,n=setup();h.login(EMAIL)
    assert h.post('/node-admin/organization-setup',data=dict(revision='0',action='save')).status_code==400
    h.clock.advance(301)
    assert h.get('/node-admin/activation-receipt').status_code==403
    with pytest.raises(ValueError,match='Existing node'):install(h.engine,n.config)


def test_binding_and_type_cannot_change():
    h,n=setup()
    with pytest.raises(ValueError):NodeSetup(h.engine,n.config|{'deployment_kind':'oem'})
    with pytest.raises(ValueError):NodeSetup(h.engine,n.config|{'deployment_kind':'official'})
    with pytest.raises(ValueError):n.save(0,'Independent name','https://node.example/logo.png')
    with pytest.raises(ValueError):n.save(0,'GuDuu-Test','javascript:alert(1)')
