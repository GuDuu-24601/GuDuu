# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored regression cases; execution awaits the owner's explicit delegation."""
import copy
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from guduu_personal.channel import channel_scope
from guduu_personal.channel import channel_identity


class ChannelScope(unittest.TestCase):
    def setUp(self):
        self.events = [
            {'type': 'm.room.member', 'state_key': '@owner:test', 'event_id': '$owner', 'content': {'membership': 'join'}},
            {'type': 'm.room.member', 'state_key': '@bot:test', 'event_id': '$bot', 'content': {'membership': 'join'}},
            {'type': 'm.room.power_levels', 'state_key': '', 'event_id': '$power', 'content': {'users_default': 0}},
        ]

    def test_order_does_not_change_scope(self):
        self.assertEqual(channel_scope.epoch('!a', self.events), channel_scope.epoch('!a', list(reversed(self.events))))

    def test_room_membership_and_permissions_are_isolated(self):
        before = channel_scope.epoch('!a', self.events)
        self.assertNotEqual(before, channel_scope.epoch('!b', self.events))
        for index, field, value in [(0, 'event_id', '$rejoined'), (1, 'content', {'membership': 'leave'}), (2, 'content', {'users_default': 50})]:
            after = copy.deepcopy(self.events)
            after[index][field] = value
            with self.assertRaisesRegex(ValueError, 'CHANNEL_SCOPE_CHANGED'):
                channel_scope.require_same('!a', after, before)

    def test_incomplete_or_duplicate_state_fails_closed(self):
        after = copy.deepcopy(self.events)
        del after[0]['event_id']
        for events in [[], after, self.events + [self.events[0]]]:
            with self.assertRaisesRegex(ValueError, 'CHANNEL_SCOPE_UNAVAILABLE'):
                channel_scope.epoch('!a', events)

    def test_removed_ai_is_never_reinvited_by_automatic_enrollment(self):
        for membership in ['leave', 'ban']:
            response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'user_id': '@bot:test'})
            bot = SimpleNamespace(get=lambda url: response)
            # No post method exists: any attempted invitation or join fails this case.
            events = [{'type': 'm.room.member', 'state_key': '@bot:test', 'content': {'membership': membership}}]
            with patch.object(channel_identity, 'install'), patch.object(channel_identity, 'save') as save, patch.object(channel_identity, 'guard', return_value=events), patch.object(channel_identity, 'credential', return_value={'user_id': '@bot:test', 'access_token': 'test'}), patch.object(channel_identity.httpx, 'Client') as client:
                client.return_value.__enter__.return_value = bot
                result = channel_identity.attach(SimpleNamespace(MATRIX='https://example.invalid'), 'actor', '@owner:test', '!room', SimpleNamespace(), 'GuDuu')
                self.assertEqual(result['state'], 'removed' if membership == 'leave' else 'blocked')
                self.assertEqual(save.call_args.args[-1]['state'], result['state'])


class PrivateChatExclusion(unittest.TestCase):
    """Every AI entry (enrollment, replies, memory, reports) passes through this guard."""
    def events(self, kind):
        rows = [('m.room.create', '', {'co.guduu.kind': kind, 'm.federate': False,
                                       'co.guduu.direct.participants': ['@owner:test', '@friend:test']}),
                ('m.room.join_rules', '', {'join_rule': 'invite'}),
                ('m.room.history_visibility', '', {'history_visibility': 'joined'})]
        rows += [('m.room.member', user, {'membership': 'join'}) for user in ('@owner:test', '@friend:test', '@bot:test')]
        return [{'type': a, 'state_key': b, 'content': c} for a, b, c in rows]

    def guard(self, kind, robot=None):
        http = SimpleNamespace(get=lambda url: SimpleNamespace(raise_for_status=lambda: None, json=lambda: self.events(kind)))
        return channel_identity.guard(SimpleNamespace(MATRIX='https://example.invalid'), http, '!room', '@owner:test', robot)

    def test_channels_pass_but_private_chats_never_do(self):
        self.assertTrue(self.guard('personal', '@bot:test'))
        for kind in ('direct.v1', 'friend.v1'):
            # An AI that joined a private chat earlier is refused as well.
            for robot in (None, '@bot:test'):
                with self.subTest(kind=kind, robot=robot), self.assertRaisesRegex(channel_identity.IdentityUnavailable, 'NOT_OWNED_PRIVATE_CHANNEL'):
                    self.guard(kind, robot)


class PrivatePairMessage(unittest.TestCase):
    def setUp(self):
        self.events = [{'type': 'm.room.member', 'state_key': user, 'content': {'membership': 'join'}}
                       for user in ('owner', 'robot')]
        self.message = {'type': 'm.room.message', 'sender': 'owner',
                        'content': {'msgtype': 'm.text', 'body': 'hello'}}

    def allowed(self, event=None, events=None):
        return channel_identity.private_pair_message(event or self.message,
            self.events if events is None else events, 'owner', 'robot')

    def test_owner_can_address_only_their_joined_ai(self):
        self.assertTrue(self.allowed())
        for sender in ('robot', 'stranger'):
            event = copy.deepcopy(self.message); event['sender'] = sender
            self.assertFalse(self.allowed(event))
        for membership in ('join', 'invite'):
            self.assertFalse(self.allowed(events=self.events + [{'type': 'm.room.member',
                'state_key': 'other', 'content': {'membership': membership}}]))
        for membership in ('leave', 'ban', 'invite'):
            events = copy.deepcopy(self.events); events[1]['content']['membership'] = membership
            self.assertFalse(self.allowed(events=events))

    def test_notices_edits_redactions_and_other_mentions_do_not_trigger(self):
        for field, value in [('msgtype', 'm.notice'), ('body', '   '),
                             ('m.relates_to', {'rel_type': 'm.replace'}),
                             ('m.mentions', {'user_ids': ['someone-else']}),
                             ('m.mentions', {'room': True})]:
            event = copy.deepcopy(self.message); event['content'][field] = value
            self.assertFalse(self.allowed(event))
        event = copy.deepcopy(self.message); event['unsigned'] = {'redacted_because': {'event_id': 'redaction'}}
        self.assertFalse(self.allowed(event))
