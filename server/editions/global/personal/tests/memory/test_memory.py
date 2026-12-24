# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure memory contracts. Authored for owner-delegated verification; no model/network."""
import unittest
from guduu_personal.memory import memory

class Memory(unittest.TestCase):
    def test_retrieval_and_no_cross_account_collection(self):
        a={};b={}
        memory.mutate(a,'memory_save',dict(id='a'*32,content='Favorite drink: green tea',enabled=True))
        self.assertEqual(memory.retrieve(b,'green tea'),[])
        self.assertEqual(memory.retrieve(a,'unrelated calculus'),[])
        self.assertEqual(memory.retrieve(a,'favorite drink')[0]['id'],'a'*32)

    def test_answer_format_crosses_languages_without_exposing_other_memories(self):
        account = {}
        for index, (content, enabled) in enumerate([
            ('Keep exactly one action total and three insights', True),
            ('I bought a journal for recording insights', True),
            ('Use four bullet points', False),
        ]):
            memory.mutate(account, 'memory_save', dict(id=f'{index:032x}', content=content, enabled=enabled))
        selected = memory.retrieve(account, '請總結社區圖書館晚間開放情況')
        self.assertEqual([row['id'] for row in selected], [f'{0:032x}'])
        account['memories'][0]['expires_at'] = 1
        self.assertEqual(memory.retrieve(account, '請總結社區圖書館晚間開放情況'), [])

    def test_suggestions_never_execute_and_are_exact_excerpts(self):
        a={}
        answer,items=memory.suggestions('OK<guduu_memory_suggestions>["invented", "I like tea"]</guduu_memory_suggestions>','I like tea',a,'t','c')
        self.assertEqual(answer,'OK');self.assertEqual(len(items),1);self.assertEqual(a,{})
        memory.suppress(a,'I like tea')
        self.assertEqual(memory.suggestions('OK<guduu_memory_suggestions>["I like tea"]</guduu_memory_suggestions>','I like tea',a,'t','c')[1],[])

    def test_quoted_or_ambiguous_commands_do_not_write(self):
        a={}
        self.assertIsNone(memory.command('Please explain "remember: a fact"',a,'t'))
        self.assertEqual(memory.command('forget: unknown',a,'t'),'not_found')
        self.assertEqual(a,{})

if __name__=='__main__':unittest.main()
