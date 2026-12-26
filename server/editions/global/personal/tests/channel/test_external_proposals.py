# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from guduu_personal.accounts import federation_state, node_mode
from guduu_personal.channel import external_proposals

CONTEXT = '12345678-1234-1234-1234-123456789012'


def surface(actions=external_proposals.INTENTS, items=None):
    return dict(version=3, context=CONTEXT, actions=list(actions),
                external=dict(version=1, items=items if items is not None else
                              [dict(room='!ext:home.example', name='Bob · far.example', peer='@bob:far.example')]))


def state(mode='open', servers=(), blocked=()):
    return dict(mode=mode, domain='home.example', servers=list(servers), blocked=list(blocked))


def block(card):
    return '```guduu-action\n' + json.dumps(card) + '\n```'


class ExternalProposals(unittest.TestCase):
    def test_tools_follow_advertised_actions(self):
        self.assertEqual([t.name for t in external_proposals.Session(surface(), state()).tools()],
                         ['prepare_external_start', 'prepare_external_block'])
        self.assertEqual([t.name for t in external_proposals.Session(surface(items=[]), state()).tools()],
                         ['prepare_external_start'], 'Starting needs no existing conversation')
        self.assertEqual(external_proposals.Session(dict(surface(), version=2), state()).tools(), [])
        no_list = surface(); del no_list['external']
        self.assertEqual(external_proposals.Session(no_list, state()).tools(), [])
        self.assertEqual(external_proposals.Session(None).tools(), [])

    def test_start_card_normalizes_the_id(self):
        session = external_proposals.Session(surface(), state())
        result = session.prepare_start({'user': ' @bob:Far.Example '})
        self.assertEqual(result['executed'], False)
        self.assertEqual(result['card'], dict(intent='app.external_start', title='Review external conversation',
                                              params=dict(context=CONTEXT, user='@bob:far.example')))
        self.assertIsNone(session.validate('Confirm below.\n' + block(result['card'])))

    def test_unreachable_people_are_explained_not_carded(self):
        cases = (
            (state('off'), '@bob:far.example', 'does not connect to other servers'),
            (None, '@bob:far.example', 'does not connect to other servers'),
            (state(blocked=['far.example']), '@bob:far.example', 'blocked that server'),
            (state('allowlist', servers=['near.example']), '@bob:far.example', 'not one of them'),
            (state(), '@bob:home.example', 'on this server'),
        )
        for setting, user, reason in cases:
            session = external_proposals.Session(surface(), setting if setting is not None else {})
            if setting is None:
                session.state = None
                with unittest.mock.patch.object(federation_state, 'current', return_value=None), self.assertRaisesRegex(ValueError, reason):
                    session.prepare_start({'user': user})
            else:
                with self.assertRaisesRegex(ValueError, 'UNREACHABLE: .*' + reason):
                    session.prepare_start({'user': user})
            self.assertEqual(session.prepared, [])
            self.assertIsNone(session.validate('That person cannot be reached: ' + reason))
        session = external_proposals.Session(surface(), state())
        for bad in ('bob', '@bob', '@Bob:far.example', '@bob:far', '#room:far.example', '@bob:far.example/x'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'INVALID_ID'):
                session.prepare_start({'user': bad})
        with self.assertRaises(ValueError):
            session.prepare_start({'user': '@bob:far.example', 'message': 'hi'})

    def test_block_card_copies_the_reported_conversation(self):
        session = external_proposals.Session(surface(), state())
        card = session.prepare_block({'room': '!ext:home.example'})['card']
        self.assertEqual(card['params'], dict(context=CONTEXT, room='!ext:home.example', name='Bob · far.example', peer='@bob:far.example'))
        with self.assertRaisesRegex(ValueError, 'UNKNOWN_CONVERSATION'):
            session.prepare_block({'room': '!other:home.example'})

    def test_only_prepared_cards_pass(self):
        session = external_proposals.Session(surface(), state())
        forged = dict(intent='app.external_start', title='Review external conversation', params=dict(context=CONTEXT, user='@eve:far.example'))
        self.assertEqual(session.validate(block(forged))['error'], 'UNVERIFIED_EXTERNAL_PROPOSAL')
        session = external_proposals.Session(surface(), state())
        card = session.prepare_start({'user': '@bob:far.example'})['card']
        self.assertIsNotNone(session.validate('Done.'), 'A prepared card must be returned')
        two = external_proposals.Session(surface(), state())
        a = two.prepare_start({'user': '@a:far.example'})['card']; b = two.prepare_start({'user': '@b:far.example'})['card']
        self.assertIsNotNone(two.validate(block(a) + block(b)), 'One person per card')
        self.assertIsNone(session.validate(block(card)))


class PrivateNetwork(unittest.TestCase):
    """A server in a private network reaches only servers in that network; Main AI says so with the card."""

    def test_card_carries_the_note(self):
        session = external_proposals.Session(surface(), dict(state(), private_network=True))
        result = session.prepare_start({'user': '@bob:far.example'})
        self.assertIn('private network', result['note'])
        self.assertEqual(result['card']['params']['user'], '@bob:far.example')
        self.assertIsNone(session.validate(block(result['card'])))
        self.assertNotIn('note', external_proposals.Session(surface(), state()).prepare_start({'user': '@bob:far.example'}))

    def test_refusals_come_first_and_blocking_has_no_note(self):
        with self.assertRaisesRegex(ValueError, 'not one of them'):
            external_proposals.Session(surface(), dict(state('allowlist', servers=['near.example']), private_network=True)
                                       ).prepare_start({'user': '@bob:far.example'})
        result = external_proposals.Session(surface(), dict(state(), private_network=True)).prepare_block({'room': '!ext:home.example'})
        self.assertNotIn('note', result)
        self.assertIsNone(federation_state.note(dict(state('off'), private_network=True)))


class FederationState(unittest.TestCase):
    def status(self, value):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [p.unlink() for p in Path(folder).iterdir()] and None or os.rmdir(folder))
        (Path(folder) / 'status.json').write_text(json.dumps(value))
        return folder

    def test_runtime_is_empty_unless_a_self_hosted_node_reports_federation(self):
        good = dict(version=1, available=True, domain='home.example', mode='allowlist', servers=['far.example'], blocked=['bad.example'], applied=True)
        folder = self.status(good)
        with unittest.mock.patch.dict(os.environ, {'PERSONAL_FEDERATION_DIR': folder}):
            with unittest.mock.patch.object(node_mode, 'SELF_HOSTED', True):
                self.assertEqual(federation_state.runtime(), {
                    'external_conversations_version': 1,
                    'federation': dict(version=1, mode='allowlist', servers=['far.example'], blocked=['bad.example'],
                                       private_network=False)})
                Path(folder, 'status.json').write_text(json.dumps(dict(good, private_network=True)))
                self.assertTrue(federation_state.runtime()['federation']['private_network'])
            with unittest.mock.patch.object(node_mode, 'SELF_HOSTED', False):
                self.assertEqual(federation_state.runtime(), {}, "GuDuu's own service never federates")
        with unittest.mock.patch.dict(os.environ, {}, clear=True), unittest.mock.patch.object(node_mode, 'SELF_HOSTED', True):
            self.assertEqual(federation_state.runtime(), {}, 'IP installs have no helper')
        for bad in (dict(good, available=False), dict(good, version=2), dict(good, mode='everyone'),
                    dict(good, servers=['bad server']), dict(good, domain=''), dict(good, blocked='x'),
                    dict(good, private_network='yes')):
            folder = self.status(bad)
            with self.subTest(bad=bad), unittest.mock.patch.dict(os.environ, {'PERSONAL_FEDERATION_DIR': folder}), \
                    unittest.mock.patch.object(node_mode, 'SELF_HOSTED', True):
                self.assertIsNone(federation_state.current())


if __name__ == '__main__':
    unittest.main()
