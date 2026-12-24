# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Stop authorization and unknown outcomes must survive subsequent task reads."""
from unittest.mock import MagicMock, Mock
import pytest
from guduu_node_org.channel_ai_agent import PersonalTaskAgent
from guduu_node_org.service import OrgError


def fixture(coding=True, state='running'):
    c = MagicMock()
    c.authority.snapshot.return_value = dict(manager=True, actor='owner', fingerprint='binding')
    data = dict(loaded_skills=['guduu-coding'] if coding else [], audience={}, steps=[],
                reason='', phase='act', remaining=[], deadline=1000, pending=None)
    c.open.return_value = data
    c.coding_request.return_value = {'state': 'uncertain'}
    agent = PersonalTaskAgent(Mock(conversation=c))
    agent.row = Mock(return_value=dict(id='a'*32, actor='owner', binding='binding',
                                     state=state, version='v', updated_at=1))
    agent.save = Mock()
    return agent, c, data


def test_new_message_persists_unknown_terminal_stop():
    agent, c, data = fixture()
    agent.pause_for_message('token', 'room', '$message')
    assert data['terminal_stop_unknown'] is True
    agent.row.return_value['state'] = 'paused'
    assert agent.view('token', 'room')['can_continue'] is False


def test_text_task_pause_does_not_stop_unrelated_workspace():
    agent, c, data = fixture(coding=False)
    agent.pause_for_message('token', 'room', '$message')
    c.coding_request.assert_not_called()
    assert data['terminal_stop_unknown'] is False


def test_other_owner_message_cannot_stop_workspace():
    agent, c, _ = fixture()
    c.authority.snapshot.return_value['actor'] = 'other'
    agent.pause_for_message('token', 'room', '$message')
    c.coding_request.assert_not_called()
    agent.save.assert_not_called()


def test_historical_stop_cannot_stop_current_workspace():
    agent, c, _ = fixture(state='delivered')
    assert agent.control('token', 'room', 'a'*32, 'stop')
    c.coding_request.assert_not_called()


def test_stop_denied_before_any_workspace_effect():
    agent, c, _ = fixture()
    c.authority.snapshot.return_value['fingerprint'] = 'changed'
    with pytest.raises(OrgError): agent.control('token', 'room', 'a'*32, 'stop')
    c.coding_request.assert_not_called()


def test_text_stop_can_continue_but_legacy_unknown_stop_cannot():
    agent, c, data = fixture(coding=False)
    agent.control('token', 'room', 'a'*32, 'stop')
    c.coding_request.assert_not_called()
    agent.row.return_value['state'] = 'stopped'
    assert agent.view('token', 'room')['can_continue'] is True
    data.pop('terminal_stop_unknown')
    assert agent.view('token', 'room')['can_continue'] is False


@pytest.mark.parametrize('reply', [{'error': 'WORKSPACE_UNAVAILABLE'}, {}, {'state': 'active'}])
def test_incomplete_stop_receipt_never_grants_continuation(reply):
    agent, c, data = fixture()
    c.coding_request.return_value = reply
    agent.control('token', 'room', 'a'*32, 'stop')
    assert data['terminal_stop_unknown'] is True
    agent.row.return_value['state'] = 'stopped'
    assert not agent.view('token', 'room')['can_continue']


def test_confirmed_workspace_stop_retains_explicit_continue():
    agent, c, data = fixture()
    c.coding_request.return_value = {'state': 'stopped'}
    agent.control('token', 'room', 'a'*32, 'stop')
    assert data['terminal_stop_unknown'] is False
    agent.row.return_value['state'] = 'stopped'
    assert agent.view('token', 'room')['can_continue']
