# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest

from guduu_personal.channel import channel_proposals


def surface(actions=channel_proposals.INTENTS):
    return dict(version=3, context='12345678-1234-1234-1234-123456789012', actions=list(actions),
                channels=dict(version=1, items=[dict(room='!mine:guduu.co', name='Trip', delete=True),
                                                dict(room='!team:guduu.co', name='Team', delete=False)]))


def block(card):
    return '```guduu-action\n' + json.dumps(card) + '\n```'


class ChannelProposals(unittest.TestCase):
    def tool(self, session, name):
        return next(t for t in session.tools() if t.name == name)

    def test_tools_follow_advertised_actions_and_joined_channels(self):
        self.assertEqual([t.name for t in channel_proposals.Session(surface()).tools()],
                         ['prepare_channel_leave', 'prepare_channel_delete'])
        self.assertEqual([t.name for t in channel_proposals.Session(surface(('app.channel_leave',))).tools()],
                         ['prepare_channel_leave'])
        empty = surface(); empty['channels']['items'] = []
        self.assertEqual(channel_proposals.Session(empty).tools(), [])
        self.assertEqual(channel_proposals.Session(dict(surface(), version=2)).tools(), [])
        self.assertEqual(channel_proposals.Session(None).tools(), [])

    def test_leave_card_uses_reported_room_and_current_name(self):
        session = channel_proposals.Session(surface())
        result = session.prepare_leave({'room': '!team:guduu.co'})
        self.assertEqual(result['executed'], False)
        self.assertEqual(result['card'], dict(intent='app.channel_leave', title='Review leaving channel',
                                              params=dict(context=surface()['context'], room='!team:guduu.co', name='Team')))
        self.assertIsNone(session.validate('Please confirm.\n' + block(result['card'])))

    def test_delete_only_for_personal_channels_the_account_created(self):
        session = channel_proposals.Session(surface())
        with self.assertRaisesRegex(ValueError, 'CHANNEL_NOT_DELETABLE'):
            session.prepare_delete({'room': '!team:guduu.co'})
        self.assertEqual(session.preparation_error[:21], 'CHANNEL_NOT_DELETABLE')
        card = session.prepare_delete({'room': '!mine:guduu.co'})['card']
        self.assertEqual(card['intent'], 'app.channel_delete')
        self.assertEqual(card['params']['name'], 'Trip')
        leave_only = channel_proposals.Session(surface(('app.channel_leave',)))
        with self.assertRaisesRegex(ValueError, 'ACTION_UNAVAILABLE'):
            leave_only.prepare_delete({'room': '!mine:guduu.co'})

    def test_unknown_room_or_extra_arguments_are_refused(self):
        session = channel_proposals.Session(surface())
        for args in ({'room': '!other:guduu.co'}, {'room': '!mine:guduu.co', 'name': 'Renamed'}, {}, {'room': 3}):
            with self.assertRaises(ValueError):
                session.prepare_leave(args)
        self.assertEqual(session.prepared, [])

    def test_model_authored_or_altered_cards_are_rejected(self):
        session = channel_proposals.Session(surface())
        forged = dict(intent='app.channel_delete', title='Delete', params=dict(context=surface()['context'], room='!team:guduu.co', name='Team'))
        self.assertEqual(session.validate(block(forged))['error'], 'UNVERIFIED_CHANNEL_PROPOSAL')
        card = session.prepare_leave({'room': '!team:guduu.co'})['card']
        renamed = json.loads(json.dumps(card)); renamed['params']['name'] = 'Other'
        self.assertIsNotNone(session.validate(block(renamed)))
        self.assertIsNotNone(session.validate(block(card) + block(card)))
        self.assertIsNone(session.validate(block(card)))

    def test_ordinary_replies_pass_and_failed_preparation_may_explain(self):
        session = channel_proposals.Session(surface())
        self.assertIsNone(session.validate('You have joined Trip and Team.'))
        transport = '<guduu_action>{"tool":"prepare_channel_delete","arguments":{"room":"!team:guduu.co"}}</guduu_action>'
        self.assertIsNotNone(session.validate(transport))
        with self.assertRaises(ValueError):
            session.prepare_delete({'room': '!team:guduu.co'})
        self.assertIsNone(session.validate('Team is a workspace channel; you can leave it instead.'))


if __name__ == '__main__':
    unittest.main()
