# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Model reaction protocol; no real model or account calls."""
import json
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.context import conversation_judgment as judgment

class MessageReaction(unittest.TestCase):
    def choose(self, extra, **kwargs):
        value = dict(judgment.fallback(), **extra)
        response = httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]})
        reactions=[]
        with patch.object(judgment.usage_transport, 'post', return_value=response) as post:
            result=judgment.choose({}, 'Please help', [], observe_reaction=reactions.append, **kwargs)
        self.assertEqual(post.call_count,1)
        return result,reactions

    def test_explicit_model_reaction_only(self):
        result,reactions=self.choose({'message_reaction':'👍'})
        self.assertEqual(result,judgment.fallback())
        self.assertEqual(reactions,['👍'])

    def test_absent_null_invalid_are_silent_without_breaking_routing(self):
        for extra in ({},{'message_reaction':None},{'message_reaction':'approved'}, {'message_reaction':True},{'message_reaction':{'emoji':'👍'}}):
            with self.subTest(extra=extra):
                result,reactions=self.choose(extra)
                self.assertEqual(result,judgment.fallback())
                self.assertEqual(reactions,[])

    def test_invalid_routing_never_emits_reaction(self):
        result,reactions=self.choose({'message_reaction':'👍','intent':'execute_anything'})
        self.assertIsNone(result)
        self.assertEqual(reactions,[])

    def test_title_and_reaction_coexist(self):
        titles=[]
        result,reactions=self.choose({'conversation_title':'Work','message_reaction':'👍'},observe_title=titles.append)
        self.assertEqual(titles,['Work'])
        self.assertEqual(reactions,['👍'])

    def test_legacy_and_non_model_do_not_get_backfilled(self):
        for doc in ({'reply':'done'}, {'message_reaction':'👍'}, {'message_reaction':{'emoji':'👍','source':'client'}}):
            self.assertIsNone(judgment.message_reaction(doc,'succeeded'))

    def test_failed_stopped_paused_hide_reaction(self):
        doc={'message_reaction':{'emoji':'👍','source':'model'}}
        for status in ('pending','succeeded'):
            self.assertEqual(judgment.message_reaction(doc,status),doc['message_reaction'])
        for status in ('stopped','uncertain','failed','budget_paused'):
            self.assertIsNone(judgment.message_reaction(doc,status))

if __name__=='__main__':unittest.main()
