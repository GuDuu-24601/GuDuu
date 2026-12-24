# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Build inert channel leave/delete proposals from the device's joined-channel report.

The report is the device's own sync state for this account. A proposal is a card the
user confirms on that device; the device rechecks membership, name and creatorship
before it leaves or deletes, and reports a verified receipt only after sync drops the room.
"""
import json
import re

from guduu_personal.execution.agent_loop import Tool

CARDS = re.compile(r'```guduu-action\s*\n([\s\S]*?)```')
INTENTS = ('app.channel_leave', 'app.channel_delete')
TITLES = {'app.channel_leave': 'Review leaving channel', 'app.channel_delete': 'Review channel deletion'}


class Session:
    def __init__(self, surface):
        self.surface = surface or {}
        channels = self.surface.get('channels') if self.surface.get('version') == 3 else None
        items = channels.get('items', []) if isinstance(channels, dict) else []
        self.channels = {v['room']: dict(v) for v in items}
        self.prepared = []
        self.recovery_pending = False
        self.preparation_error = None

    def tools(self):
        if not self.channels:
            return []
        actions = self.surface.get('actions', [])
        result = []
        room = {'room': {'description': 'Exact room id from the reported channels list', 'required': True, 'max': 255}}
        if 'app.channel_leave' in actions:
            result.append(Tool('prepare_channel_leave',
                'Prepare an inert confirmation card for leaving one joined channel. Reads the device-reported channel list '
                'and supplies the current name; does not leave. Copy the returned card exactly.', room, self.prepare_leave))
        if 'app.channel_delete' in actions:
            result.append(Tool('prepare_channel_delete',
                'Prepare an inert confirmation card for deleting one personal channel this account created (delete true in the list). '
                'Deleting removes the other members, then leaves and forgets the channel. Does not delete. Copy the returned card exactly.',
                room, self.prepare_delete))
        return result

    def prepare(self, intent, args):
        self.preparation_error = None
        try:
            return self.card(intent, args)
        except ValueError as exc:
            self.preparation_error = str(exc)
            raise

    def prepare_leave(self, args):
        return self.prepare('app.channel_leave', args)

    def prepare_delete(self, args):
        return self.prepare('app.channel_delete', args)

    def card(self, intent, args):
        if intent not in self.surface.get('actions', []):
            raise ValueError('ACTION_UNAVAILABLE')
        if set(args) != {'room'} or type(args['room']) is not str:
            raise ValueError('Provide exactly the room id')
        item = self.channels.get(args['room'])
        if not item:
            raise ValueError('UNKNOWN_CHANNEL: use the exact room id from the reported channels list')
        if intent == 'app.channel_delete' and item['delete'] is not True:
            raise ValueError('CHANNEL_NOT_DELETABLE: only a personal channel this account created can be deleted; offer leaving instead')
        card = dict(intent=intent, title=TITLES[intent],
                    params=dict(context=self.surface['context'], room=item['room'], name=item['name']))
        self.prepared.append(card)
        return {'card': card, 'executed': False, 'requires_confirmation': True}

    def validate(self, reply):
        if '<guduu_action' in reply and re.search(r'"tool"\s*:\s*"prepare_channel_(?:leave|delete)"', reply):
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
        return {'error': 'UNVERIFIED_CHANNEL_PROPOSAL', 'executed': False,
                'recovery': 'The request remains unresolved. Call prepare_channel_leave or prepare_channel_delete with the exact room id '
                            'from the reported channels list using <guduu_action> tool transport, then return its exact card. '
                            'Offer one channel per card. If no listed channel matches, ask which one without a card. '
                            'No channel has been left or deleted.'}
