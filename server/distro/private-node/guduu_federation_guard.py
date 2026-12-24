# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Matrix federation guard for self-hosted GuDuu nodes (a Synapse module).

Only invite-only
"external conversations" (`co.guduu.kind: external.v1`) federate. Every other room
keeps `m.federate: false`, so turning federation on never exposes existing rooms,
workspaces, AI-avatar chats or task channels. Servers the owner blocks can neither
invite this server's users nor send events to it.
"""
import re

EXTERNAL = 'external.v1'
MODES = ('off', 'allowlist', 'open')
SERVER = re.compile(r'(?=.{1,255}$)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?')

try:
    from synapse.module_api import NOT_SPAM
    from synapse.module_api.errors import Codes
    FORBIDDEN = Codes.FORBIDDEN
except ImportError:  # Unit tests run without Synapse.
    NOT_SPAM, FORBIDDEN = 'NOT_SPAM', 'M_FORBIDDEN'


def server_of(user_id):
    return user_id.split(':', 1)[1].lower() if isinstance(user_id, str) and ':' in user_id else ''


def federating(room_config):
    content = room_config.get('creation_content') or {}
    return content.get('m.federate', True) is not False


def external_room(room_config):
    """An invite-only external conversation: never public, never listed, no alias."""
    content = room_config.get('creation_content') or {}
    if content.get('co.guduu.kind') != EXTERNAL or room_config.get('visibility', 'private') != 'private':
        return False
    if room_config.get('preset', 'private_chat') not in ('private_chat', 'trusted_private_chat') or room_config.get('room_alias_name'):
        return False
    for event in room_config.get('initial_state') or []:
        if isinstance(event, dict) and event.get('type') == 'm.room.join_rules':
            if (event.get('content') or {}).get('join_rule') != 'invite':
                return False
    return True


class FederationGuard:
    @staticmethod
    def parse_config(config):
        if type(config) is not dict or set(config) != {'mode', 'blocked'} or config['mode'] not in MODES:
            raise ValueError('Invalid federation guard configuration')
        blocked = config['blocked']
        if type(blocked) is not list or len(blocked) > 1000 or not all(type(s) is str and SERVER.fullmatch(s) for s in blocked):
            raise ValueError('Invalid blocked servers')
        return {'mode': config['mode'], 'blocked': frozenset(blocked)}

    def __init__(self, config, api):
        self.mode, self.blocked, self.api = config['mode'], config['blocked'], api
        api.register_spam_checker_callbacks(
            user_may_create_room=self.user_may_create_room,
            user_may_invite=self.user_may_invite,
            federated_user_may_invite=self.federated_user_may_invite,
            check_event_for_spam=self.check_event_for_spam)

    async def user_may_create_room(self, user_id, room_config):
        # With federation off nothing leaves the server, so rooms behave as before.
        if self.mode == 'off' or not federating(room_config) or external_room(room_config):
            return NOT_SPAM
        return FORBIDDEN

    async def user_may_invite(self, inviter, invitee, room_id):
        server = server_of(invitee)
        if server == self.api.server_name.lower():
            return NOT_SPAM
        if self.mode == 'off' or server in self.blocked:
            return FORBIDDEN
        state = await self.api.get_room_state(room_id, [('m.room.create', '')])
        create = state.get(('m.room.create', ''))
        content = getattr(create, 'content', None) or {}
        if content.get('co.guduu.kind') != EXTERNAL or content.get('m.federate', True) is False:
            return FORBIDDEN
        return NOT_SPAM

    async def federated_user_may_invite(self, event):
        if self.mode == 'off' or server_of(event.sender) in self.blocked:
            return FORBIDDEN
        return NOT_SPAM

    async def check_event_for_spam(self, event):
        return FORBIDDEN if server_of(event.sender) in self.blocked else NOT_SPAM
