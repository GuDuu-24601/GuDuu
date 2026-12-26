# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Build inert external-conversation proposals: chatting with someone on another server, or
blocking the person of a reported external conversation.

prepare_external_start checks this node's federation setting as its helper last applied it,
so Main AI can explain why someone cannot be reached. A proposal is a card the user confirms
on the device; the device checks the setting and the ID again before it creates the room,
and reports a verified receipt only once the invitation is confirmed.
"""
import json
import re

from guduu_personal.accounts import federation_state
from guduu_personal.execution.agent_loop import Tool

CARDS = re.compile(r'```guduu-action\s*\n([\s\S]*?)```')
INTENTS = ('app.external_start', 'app.external_block')
TITLES = {'app.external_start': 'Review external conversation', 'app.external_block': 'Review blocking'}
LOCAL = re.compile(r'[a-z0-9._=\-/+]+')


class Session:
    def __init__(self, surface, state=None):
        self.surface = surface or {}
        external = self.surface.get('external') if self.surface.get('version') == 3 else None
        self.available = isinstance(external, dict) and any(a in self.surface.get('actions', []) for a in INTENTS)
        self.rooms = {v['room']: dict(v) for v in external.get('items', [])} if self.available else {}
        self.state = state
        self.prepared = []
        self.recovery_pending = False
        self.preparation_error = None

    def tools(self):
        if not self.available:
            return []
        actions = self.surface.get('actions', [])
        result = []
        if 'app.external_start' in actions:
            result.append(Tool('prepare_external_start',
                'Prepare an inert confirmation card for starting a conversation with someone on another Matrix server. '
                "Checks this server's federation setting, allowlist and blocked servers; when that person cannot be reached it "
                'returns the reason instead. Does not create anything. Copy the returned card exactly.',
                {'user': {'description': 'Full Matrix ID on another server, such as @name:example.com', 'required': True, 'max': 255}},
                self.prepare_start))
        if 'app.external_block' in actions and self.rooms:
            result.append(Tool('prepare_external_block',
                'Prepare an inert confirmation card for blocking the person of one reported external conversation: '
                'they are ignored on this account and the conversation is left. Does not block. Copy the returned card exactly.',
                {'room': {'description': 'Exact room id from the reported external list', 'required': True, 'max': 255}},
                self.prepare_block))
        return result

    def prepare(self, intent, args):
        self.preparation_error = None
        try:
            return self.card(intent, args)
        except ValueError as exc:
            self.preparation_error = str(exc)
            raise

    def prepare_start(self, args):
        return self.prepare('app.external_start', args)

    def prepare_block(self, args):
        return self.prepare('app.external_block', args)

    def card(self, intent, args):
        if intent not in self.surface.get('actions', []):
            raise ValueError('ACTION_UNAVAILABLE')
        if intent == 'app.external_start':
            if set(args) != {'user'} or type(args['user']) is not str:
                raise ValueError('Provide exactly the full ID')
            user = args['user'].strip()
            local, colon, server = user[1:].partition(':') if user.startswith('@') else ('', '', '')
            server = server.lower()
            if not colon or len(user) > 255 or not LOCAL.fullmatch(local) or not federation_state.SERVER.fullmatch(server):
                raise ValueError('INVALID_ID: ask for the full ID, such as @name:example.com')
            user = '@' + local + ':' + server
            state = self.state if self.state is not None else federation_state.current()
            reason = federation_state.refusal(state, server)
            if reason:
                raise ValueError('UNREACHABLE: ' + reason)
            params = dict(context=self.surface['context'], user=user)
            caution = federation_state.note(state)
        else:
            caution = None
            if set(args) != {'room'} or type(args['room']) is not str:
                raise ValueError('Provide exactly the room id')
            item = self.rooms.get(args['room'])
            if not item:
                raise ValueError('UNKNOWN_CONVERSATION: use the exact room id from the reported external list')
            params = dict(context=self.surface['context'], room=item['room'], name=item['name'], peer=item['peer'])
        card = dict(intent=intent, title=TITLES[intent], params=params)
        self.prepared.append(card)
        result = {'card': card, 'executed': False, 'requires_confirmation': True}
        if caution:
            # Main AI tells the user this together with the card.
            result['note'] = caution
        return result

    def validate(self, reply):
        if '<guduu_action' in reply and re.search(r'"tool"\s*:\s*"prepare_external_(?:start|block)"', reply):
            self.recovery_pending = True
        cards = []
        for raw in CARDS.findall(reply):
            try:
                card = json.loads(raw)
            except ValueError:
                continue
            if isinstance(card, dict) and card.get('intent') in INTENTS:
                cards.append(card)
        if not cards:
            if not self.prepared and (not self.recovery_pending or self.preparation_error):
                return None
        elif len(cards) == 1 and cards[0] in self.prepared:
            self.recovery_pending = False
            return None
        self.recovery_pending = True
        return {'error': 'UNVERIFIED_EXTERNAL_PROPOSAL', 'executed': False,
                'recovery': 'The request remains unresolved. Call prepare_external_start with the full ID, or prepare_external_block '
                            'with the exact room id from the reported external list, using <guduu_action> tool transport, then return '
                            'its exact card. One person per card. If the tool explained why someone cannot be reached, say that '
                            'without a card. Nothing has been created or blocked.'}
