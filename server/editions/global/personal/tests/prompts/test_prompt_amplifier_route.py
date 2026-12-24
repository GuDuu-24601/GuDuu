# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated Flask route and catalog integration, with denied provider I/O."""
import json
import hashlib
from guduu_personal.prompts import prompt_amplifier_context as context
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from guduu_personal.prompts import prompt_amplifier_api as amplifier
import test_sessions as fixture


class Route(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state

    def setUp(self):
        fixture.Sessions.setUp(self)
        with fixture.service.database() as c:
            c.execute('DROP TABLE IF EXISTS prompt_amplifications')
        self.env = patch.dict('os.environ', PERSONAL_PROMPT_AMPLIFIER='1')
        self.env.start(); self.addCleanup(self.env.stop)
        self.initial = self.state()
        self.body = dict(action='amplify', revision=self.initial['revision'],
            thread=self.initial['thread'], id='f'*32, consent=True, draft='/help',
            mode='visible', ambition='standard', input_kind='text')
        with fixture.service.database() as c:
            a = fixture.service.account(c, 'one')
            a['enabled'] = True
            fixture.service.save(c, 'one', a)

    def seed_sources(self, actor='one', thread='b'*32, kind='text', binding=None):
        service=fixture.service
        with service.database() as c:
            a=service.account(c,actor)
            meta=dict(bot='personal-main',binding=binding or service.binding(a))
            c.execute('INSERT OR REPLACE INTO conversations VALUES (?,?,?,?,?)',(actor,thread,1,1,service.seal(actor,'thread:'+thread,meta)))
            c.execute('INSERT OR REPLACE INTO turns VALUES (?,?,?,?,?,?)',(actor,'c'*32,thread,'succeeded',1,service.seal(actor,'c'*32,{'text':'Earlier synthetic user request'})))
            service.attachments.install(c)
            doc=dict(kind=kind,text='Synthetic file facts: budget 20.',name='context.txt')
            c.execute('INSERT OR REPLACE INTO attachments VALUES (?,?,?,?,?,?)',(actor,'d'*32,thread,'c'*32,1,service.seal(actor,'attachment:'+'d'*32,doc)))
        return thread

    def test_picker_reads_only_owned_personal_sources_without_model(self):
        self.seed_sources(); self.seed_sources(actor='two',thread='e'*32)
        with patch.object(fixture.service,'model_settings') as model:
            result=self.call(dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread']))
            self.assertEqual(result.status_code,200)
            rows=result.json['amplifier_context']['sources']
            self.assertEqual({r['kind'] for r in rows},{'history','attachment'})
            self.assertEqual({r['thread'] for r in rows},{'b'*32})
            model.assert_not_called()

    def test_cross_thread_and_file_context_resolve_exact_text(self):
        thread=self.seed_sources()
        with fixture.service.database() as c:
            account=fixture.service.account(c,'one')
            body=dict(self.body,context_turns=[dict(id='c'*32,thread=thread,sha256=hashlib.sha256(b'Earlier synthetic user request').hexdigest())],
                      context_files=[dict(id='d'*32,thread=thread,sha256=hashlib.sha256(b'Synthetic file facts: budget 20.').hexdigest())])
            self.assertEqual(context.resolve_sources(fixture.service,c,'one',body,account),
                (('history:'+'c'*32,'Earlier synthetic user request'),('attachment:'+'d'*32,'Synthetic file facts: budget 20.')))
            with self.assertRaises(fixture.service.Rejected):
                context.resolve_sources(fixture.service,c,'two',body,account)

    def test_picker_excludes_foreign_binding_and_nontext_media(self):
        self.seed_sources(binding='foreign')
        result=self.call(dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread']))
        self.assertEqual(result.json['amplifier_context']['sources'],[])
        self.seed_sources(kind='image')
        result=self.call(dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread']))
        self.assertEqual([v['kind'] for v in result.json['amplifier_context']['sources']],['history'])

    def test_picker_excludes_rooms_revoked_files_and_invalid_text(self):
        thread=self.seed_sources()
        body=dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread'])
        with fixture.service.database() as c:
            a=fixture.service.account(c,'one')
            c.execute('UPDATE conversations SET document=? WHERE id=?',(fixture.service.seal('one','thread:'+thread,dict(bot='room',binding=fixture.service.binding(a))),thread))
        self.assertEqual(self.call(body).json['amplifier_context']['sources'],[])
        self.seed_sources()
        with fixture.service.database() as c:
            c.execute('UPDATE turns SET document=? WHERE id=?',(fixture.service.seal('one','c'*32,dict(text='old',memory_revision=1)),'c'*32))
        self.assertEqual(self.call(body).json['amplifier_context']['sources'],[])
        self.seed_sources()
        original=fixture.service.unseal
        def malformed(actor,kind,data):
            return dict(kind='text',text='\ud800') if kind.startswith('attachment:') else original(actor,kind,data)
        with patch.object(fixture.service,'unseal',side_effect=malformed):
            self.assertEqual([v['kind'] for v in self.call(body).json['amplifier_context']['sources']],['history'])

    def test_parsed_pdf_text_keeps_pages_and_empty_scan_is_excluded(self):
        thread=self.seed_sources()
        with fixture.service.database() as c:
            account=fixture.service.account(c,'one')
            for pages,expected in [([{'page':2,'text':'Verified page text'}],'Page 2:\nVerified page text'),([{'page':1,'text':''}],None)]:
                doc={'kind':'pdf','name':'source.pdf','pages':pages}
                c.execute('UPDATE attachments SET document=?',(fixture.service.seal('one','attachment:'+'d'*32,doc),))
                if expected is None:
                    with self.assertRaises(fixture.service.Rejected): context.file_text(fixture.service,c,'one',thread,'d'*32,account)
                else:
                    self.assertEqual(context.file_text(fixture.service,c,'one',thread,'d'*32,account)[0],expected)

    def test_apply_recheck_fails_after_source_delete_without_model(self):
        thread=self.seed_sources()
        body=dict(action='amplify_context_check',thread=self.initial['thread'],revision=self.initial['revision'],
                  context_files=[dict(id='d'*32,thread=thread,sha256=hashlib.sha256(b'Synthetic file facts: budget 20.').hexdigest())])
        with patch.object(fixture.service,'model_settings') as model:
            self.assertTrue(self.call(body).json['amplifier_context_valid'])
            with fixture.service.database() as c: c.execute('DELETE FROM attachments')
            self.assertEqual(self.call(body).status_code,409)
            model.assert_not_called()

    def test_deleted_or_mutated_file_rejected(self):
        thread=self.seed_sources()
        with fixture.service.database() as c:
            account=fixture.service.account(c,'one')
            body=dict(self.body,context_files=[dict(id='d'*32,thread=thread,sha256='f'*64)])
            with self.assertRaises(fixture.service.Rejected): context.resolve_sources(fixture.service,c,'one',body,account)
            c.execute('DELETE FROM attachments')
            with self.assertRaises(fixture.service.Rejected): context.resolve_sources(fixture.service,c,'one',body,account)

    def test_combined_selection_limit_and_cross_source_redaction(self):
        self.seed_sources()
        entry=dict(id='d'*32,thread='b'*32,sha256=hashlib.sha256(b'Synthetic file facts: budget 20.').hexdigest())
        self.assertFalse(context.selections(dict(mode='visible',context_files=[dict(entry,id=str(i)*32) for i in range(4)])))
        body=dict(self.body,draft='Use selected file',context_files=[entry])
        with patch.object(amplifier.threading,'Thread') as worker:
            self.assertEqual(self.call(body).json['amplification']['status'],'pending')
            args=worker.call_args.kwargs['args']
        with fixture.service.database() as c:
            amplifier.redact_thread(fixture.service,c,'one','b'*32)
        with patch.object(amplifier,'post') as post:
            amplifier._run(*args); post.assert_not_called()
        with fixture.service.database() as c:
            row=c.execute('SELECT status,document FROM prompt_amplifications').fetchone()
            self.assertEqual(row['status'],'expired')
            self.assertNotIn('Synthetic file facts',json.dumps(fixture.service.unseal('one','amplify:'+body['id'],row['document'])))

    def test_skip_does_not_renew_github_or_create_turn(self):
        with patch.object(fixture.service.github_connection, 'renew') as renew:
            result = self.call(self.body)
            renew.assert_not_called()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['amplification']['status'], 'skipped')
        self.assertEqual(self.state()['turns'], [])

    def test_cross_account_thread_rejected(self):
        self.state('two')
        result = self.call(self.body, actor='two')
        self.assertEqual(result.status_code, 409)

    def test_feature_off_is_discoverable_and_unavailable(self):
        with patch.dict('os.environ', PERSONAL_PROMPT_AMPLIFIER='0'):
            self.assertEqual(self.call(self.body).status_code, 409)
            result = self.call({'action':'capability_catalog','ids':['composer.amplify']})
            self.assertEqual(result.status_code, 200)
            item = result.json['capability_catalog']['items'][0]
            self.assertEqual(item['state'], 'not_enabled')
            self.assertEqual(item['recovery']['kind'], 'original_draft')

    def test_extra_metadata_cannot_expand_context(self):
        self.assertEqual(self.call(dict(self.body, sources=['foreign'])).status_code, 400)

    def test_admit_poll_and_encrypted_receipt_without_chat_turn(self):
        body = dict(self.body, draft='DraftOnlyPrivateMarker')
        spec = dict(goal='Explain the draft', scope='Draft', constraints=[],
                    outputForm='Explanation', acceptance='Review explanation',
                    ambition='standard', sources=['draft'])
        response = SimpleNamespace(status_code=200, content=b'{}', json=lambda: {
            'choices':[{'finish_reason':'stop','message':{'content':json.dumps(spec)}}]})
        def inline(*, target, args, daemon):
            return SimpleNamespace(start=lambda:target(*args))
        with patch.object(amplifier.threading, 'Thread', side_effect=inline), \
             patch.object(amplifier, 'post', return_value=response) as provider, \
             patch.object(fixture.service, 'model_settings', return_value={
                 '_optional_dispatch': ('amplifier',), '_meter':SimpleNamespace(before_dispatch=None)}):
            self.assertEqual(self.call(body).status_code, 200)
            poll = {k:body[k] for k in ('id','thread','revision')} | {'action':'amplify_status'}
            result = self.call(poll)
            self.assertEqual(result.json['amplification']['status'], 'ready')
            self.assertEqual(self.call(body).json['amplification']['status'], 'ready')
            self.assertEqual(provider.call_count, 1)
        with fixture.service.database() as c:
            stored = c.execute('SELECT document FROM prompt_amplifications WHERE actor=? AND id=?',
                               ('one', body['id'])).fetchone()['document']
            self.assertNotIn(body['draft'], stored)
        self.assertEqual(self.state()['turns'], [])


if __name__ == '__main__':
    unittest.main()
