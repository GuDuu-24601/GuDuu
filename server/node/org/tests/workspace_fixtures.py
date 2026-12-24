# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A private room with two members and a personal room owned by one of them."""
import copy
from urllib.parse import unquote

import pytest
from test_workspace import linked  # noqa: F401


@pytest.fixture
def direct(linked):  # noqa: F811
    a, events, identity, joined, mxid, room, setup = linked
    pair = [mxid(setup[i].subject) for i in (1, 2)]
    events[0]['content'] = {'room_version': '11', 'm.federate': False, 'co.guduu.kind': 'direct.v1', 'co.guduu.direct.participants': pair}
    events.append({'type': 'm.room.join_rules', 'state_key': '', 'content': {'join_rule': 'invite'}})
    states = {room: events}

    def transport(path, token):
        assert token == 'test-token'
        if path == '/account/whoami': return {'user_id': identity[0]}
        if path == '/joined_rooms': return {'joined_rooms': joined[0]}
        return copy.deepcopy(states[unquote(path.split('/')[2])])
    a.verifier.transport = transport
    return None, room, events, identity, joined, pair, states, a


@pytest.fixture
def personal(direct):
    _, room, events, identity, joined, pair, states, a = direct
    events[0]['content'] = {'room_version': '11', 'm.federate': False, 'co.guduu.kind': 'personal'}
    events[0]['sender'] = pair[0]
    events.append({'type': 'm.room.history_visibility', 'state_key': '', 'content': {'history_visibility': 'shared'}})
    return None, room, events, identity, joined, pair, states, a
