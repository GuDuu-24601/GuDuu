# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether this self-hosted node talks to other Matrix servers, as its offline helper last applied it.

The installer's federation helper writes status.json into PERSONAL_FEDERATION_DIR (domain
installs only). The App uses this to offer external conversations, and Main AI uses it to
explain why someone on another server can or cannot be reached. GuDuu's own service and IP
installs have no such folder, so they report nothing and the feature stays hidden.
"""
import json
import os
import re
from pathlib import Path

from guduu_personal.accounts import node_mode

MODES = ('off', 'allowlist', 'open')
SERVER = re.compile(r'(?=.{1,255}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?::[0-9]{1,5})?')
LIMIT = 100


def current():
    """{'mode', 'servers', 'blocked', 'domain', 'private_network'} or None when this node cannot federate."""
    folder = os.environ.get('PERSONAL_FEDERATION_DIR')
    if not node_mode.SELF_HOSTED or not folder:
        return None
    try:
        value = json.loads((Path(folder) / 'status.json').read_text())
    except (OSError, ValueError):
        return None
    if type(value) is not dict or value.get('version') != 1 or value.get('available') is not True:
        return None
    if value.get('mode') not in MODES or type(value.get('domain')) is not str or not SERVER.fullmatch(value['domain']):
        return None
    lists = {}
    for key in ('servers', 'blocked'):
        items = value.get(key, [])
        if type(items) is not list or len(items) > LIMIT or any(type(v) is not str or not SERVER.fullmatch(v) for v in items):
            return None
        lists[key] = sorted(set(items))
    if type(value.get('private_network', False)) is not bool:
        return None
    return {'mode': value['mode'], 'domain': value['domain'], **lists, 'private_network': value.get('private_network', False)}


def runtime():
    """The runtime fields the App reads; empty when this node cannot federate."""
    state = current()
    if state is None:
        return {}
    return {
        'external_conversations_version': 1,
        'federation': {'version': 1, 'mode': state['mode'], 'servers': state['servers'], 'blocked': state['blocked'],
                       'private_network': state['private_network']},
    }


def note(state):
    """What to tell the user even when a server may be reached, or None."""
    if state and state['mode'] != 'off' and state.get('private_network'):
        return ('This server is in a private network: only servers in the same network can reach it, and it can reach '
                'only them. If the other server is outside that network, the invitation will not arrive.')
    return None


def refusal(state, server):
    """Why this node will not talk to `server`, in plain words, or None when it may."""
    if state is None or state['mode'] == 'off':
        return ('This server does not connect to other servers. Its administrator can turn this on in the setup page '
                '(/personal-ai/setup) or with the federation command on the server.')
    if server == state['domain']:
        return 'That ID is on this server. Use a friend request or direct message instead.'
    if server in state['blocked']:
        return "This server's administrator has blocked that server."
    if state['mode'] == 'allowlist' and server not in state['servers']:
        return ('This server only connects to servers its administrator chose, and that server is not one of them. '
                'The administrator can add it in the setup page.')
    return None
