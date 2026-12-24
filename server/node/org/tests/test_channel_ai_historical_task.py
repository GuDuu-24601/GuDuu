# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Historical task selection must not substitute a newer task's execution."""
from unittest.mock import Mock, MagicMock
import pytest
from guduu_node_org.channel_ai_service import ChannelAIService
from guduu_node_org.service import OrgError


def service():
    conversation = MagicMock()
    conversation.authority.snapshot.return_value = dict(members={}, manager=True, personal=True)
    conversation.read.return_value = dict(turns=[
        dict(id='a'*32, result=None, semantic_target=None),
        dict(id='b'*32, result=None, semantic_target='a'*32),
        dict(id='c'*32, result=None, semantic_target=None)])
    conversation.engine.connect.return_value.__enter__ = Mock(return_value=Mock())
    conversation.engine.connect.return_value.__exit__ = Mock(return_value=False)
    conn = conversation.engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.scalars.return_value = []
    conversation.where.return_value = []
    result = ChannelAIService(conversation, Mock())
    result.agent = Mock()
    return result


def test_historical_followup_selects_its_original_run():
    value = service()
    value.agent.view.return_value = {'turn_id': 'a'*32}
    assert value.read('token', 'room', 'room', 'b'*32)['execution']['turn_id'] == 'a'*32
    value.agent.view.assert_called_once_with('token', 'room', 'a'*32)


def test_unreadable_source_does_not_fall_back_to_latest():
    value = service()
    with pytest.raises(OrgError): value.read('token', 'room', 'room', 'd'*32)
    value.agent.view.assert_not_called()


def test_missing_historical_job_stays_empty():
    value = service()
    value.agent.view.return_value = None
    assert value.read('token', 'room', 'room', 'a'*32)['execution'] is None
