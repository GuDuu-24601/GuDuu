# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression cases for channel/platform compatibility; not run without delegation."""
import re
import unittest
from guduu_personal.channel.channel_request import model_request_id
from guduu_personal.billing.usage_transport import MeteredCall
from guduu_personal.billing.weekly_usage import UsageError


class ChannelRequest(unittest.TestCase):
    def test_gateway_format_for_every_channel_call(self):
        for purpose in ('channel-mention', 'channel-auto', 'task-memory'):
            identity = model_request_id('owner', purpose, 'channel-' + 'a' * 64)
            self.assertIsNotNone(re.fullmatch('[a-f0-9]{32}', identity))
            self.assertEqual(identity, model_request_id('owner', purpose, 'channel-' + 'a' * 64))

    def test_same_event_different_owners_cannot_collide(self):
        ids = {model_request_id(owner, purpose, 'same-event')
               for owner in ('alice', 'bob')
               for purpose in ('channel-mention', 'channel-auto', 'task-memory')}
        self.assertEqual(len(ids), 6)
        self.assertNotEqual(model_request_id('alice', 'channel-mention', 'same-event'),
                            model_request_id('alice', 'channel-mention', 'next-event'))

    def test_channel_calls_still_reserve_and_settle_usage(self):
        class Journal:
            def __init__(self): self.calls = []
            def reserve_tokens(self, *args): self.calls.append(('reserve', args))
            def settle(self, *args, **kwargs): self.calls.append(('settle', args, kwargs))
        for purpose in ('channel-mention', 'channel-auto', 'task-memory'):
            journal = Journal()
            meter = MeteredCall(journal, 'personal', 'owner', task='task', purpose=purpose, model='model')
            meter.reserve([{'role': 'user', 'content': 'hello'}], 2048)
            self.assertEqual(journal.calls[0][1][4], purpose)
            meter.dispatch()
            meter.finish({'prompt_tokens': 1, 'completion_tokens': 2})
            self.assertFalse(journal.calls[1][2]['not_dispatched'])
            meter.finish()
            self.assertEqual(len(journal.calls), 2)

    def test_unknown_purpose_is_still_rejected(self):
        with self.assertRaises(UsageError):
            MeteredCall(None, 'personal', 'owner', task='task', purpose='unapproved-tool', model='model')
