# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
import hashlib
import json
import sqlite3
import unittest
from types import SimpleNamespace

from guduu_personal.channel import main_chat_send
from guduu_personal.goals import goal_evidence_transport
from guduu_personal.memory import history_recall
from guduu_personal.context import private_chat_context as ctx
from guduu_personal.privacy import privacy_media_transport as media


class PrivateContextTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('create table turns(actor, id, thread, status, created, document)')
        self.db.execute('create table deleted_conversations(actor,id)')
        self.host = SimpleNamespace(unseal=lambda actor,turn,doc: json.loads(doc))
        self.account = {'thread':'current'}
        for actor,thread,marker in [('me','old','Friday'),('other','theirs','PRIVATE')]:
            self.db.execute('insert into turns values(?,?,?,?,?,?)',
                            (actor,marker,thread,'succeeded',1,json.dumps({'text':'parcel locker '+marker})))

    def test_switch_owner_sources_and_deletion(self):
        def select():
            return ctx.memories(self.host,self.db,'me',self.account,False,'parcel locker')
        self.assertEqual(select(),[])
        self.account['history_recall'] = {'enabled':True,'privacy_token':history_recall.privacy_token(self.account)}
        rows = select()
        self.assertEqual([r['content'] for r in rows],['parcel locker Friday'])
        reply,sources = ctx.citations('Answer [memory:history:Friday] [memory:invented]',rows)
        self.assertEqual(reply,'Answer 〔1〕 ')
        self.assertEqual(ctx.citations('Answer',rows)[1],sources)
        def visible():
            return ctx.available_sources(self.host,self.db,'me',self.account,sources,False)
        self.assertEqual(visible()[0]['origin']['turn'],'Friday')
        self.db.execute('insert into deleted_conversations values(?,?)',('me','old'))
        self.assertEqual(select(),[])
        self.assertEqual(visible(),[])

    def test_private_profile_query_preserves_authorized_content_and_source(self):
        note = dict(id='a'*32, version=1, source='manual', enabled=True,
                    content='Upper terrace', profile=dict(kind='person', name='Iris', field='seat'))
        self.account['memories'] = [note, dict(note, id='b'*32, enabled=False, content='Retired')]
        query = 'Where does Iris sit?'
        def recall():
            return ctx.memories(self.host, self.db, 'me', self.account, False, query)
        self.assertEqual(recall(), [])
        self.account['history_recall'] = {'enabled':True, 'privacy_token':history_recall.privacy_token(self.account)}
        rows = recall()
        self.assertEqual([r['id'] for r in rows], [note['id']])
        self.assertEqual(rows[0]['origin'], {'kind':'manual'})
        messages, _ = ctx.build([{}, {'content':query}], [], rows)
        payload = json.loads(messages[-1]['content'])['private_memories']
        self.assertEqual(len(payload), 1)
        for part in ('Iris', 'seat', 'Upper terrace'):
            self.assertIn(part, payload[0]['text'])
        note['enabled'] = False
        self.assertEqual(recall(), [])

    def test_private_profile_top_hit_and_origin_across_two_small_accounts(self):
        for actor, names in [('me', ['Alder','Birch','Cedar','Dahlia','Elm']),
                             ('other', ['Fir','Ginkgo','Hazel','Iris','Juniper'])]:
            account = {'thread':'current', 'memories':[]}
            for name in names:
                for field in ('drink', 'mentor', 'delivery'):
                    number = len(account['memories'])
                    source = f'{actor}-{number}'
                    self.db.execute('insert into turns values(?,?,?,?,?,?)',
                                    (actor, source, 'prior', 'succeeded', 1, json.dumps({'text':'entry'})))
                    account['memories'].append(dict(id=f'{number:032x}', version=1, source='chat',
                        source_verified=True, source_turn=source, enabled=True, content=f'Marker {number}',
                        profile=dict(kind='group' if field=='delivery' else 'person', name=name, field=field)))
            account['history_recall'] = {'enabled':True, 'privacy_token':history_recall.privacy_token(account)}
            for note in account['memories']:
                profile = note['profile']
                query = f"What {profile['field']} did {profile['name']} mention?"
                with self.subTest(actor=actor, query=query):
                    rows = ctx.memories(self.host, self.db, actor, account, False, query)
                    self.assertEqual(rows[0]['id'], note['id'])
                    self.assertEqual(rows[0]['origin']['turn'], note['source_turn'])

    def test_local_gmail_draft_uses_only_typed_recipients_and_chosen_originals(self):
        request = "Draft to first@example.invalid and cc other@example.invalid"
        file = dict(id='a'*32, name='note.txt', size=6, digest='b'*64, original=True, kind='text')
        messages, _ = ctx.build([{}, {'content':request}], [file], [])
        context = json.loads(messages[-1]['content'])
        self.assertEqual(context['recipient_options'], ['recipient_1', 'recipient_2'])
        self.assertEqual(context['request'], 'Draft to recipient_1 and cc recipient_2')
        self.assertEqual(context['attachable_files'], [{'id':'attachment_1', 'name':file['name']}])
        draft = dict(to='recipient_1', cc=['recipient_2'], subject='Hello', body='Preview', attachments=['attachment_1'])
        def preview(**changes):
            reply = 'Review <guduu_email_draft>' + json.dumps({**draft, **changes}) + '</guduu_email_draft>'
            return ctx.local_draft(reply, request, [file])
        clean, saved = preview()
        self.assertEqual(clean, 'Review')
        self.assertEqual((saved['state'], saved['to'], saved['cc'], saved['body']),
                         ('draft', 'first@example.invalid', ['other@example.invalid'], 'Preview'))
        self.assertEqual(saved['attachments'][0]['digest'], file['digest'])
        self.assertEqual(preview(to=['recipient_1']), (clean, saved))
        for primary in ([], ['recipient_1', 'recipient_2'], ['recipient_3'],
                        ['from-memory@example.invalid'], [['recipient_1']], [None]):
            with self.subTest(primary=primary):
                self.assertIsNone(preview(to=primary)[1])
        for change in [dict(to='from-memory@example.invalid'),dict(bcc=['recipient_3']),
                       dict(cc=['recipient_1']),dict(attachments=['unknown']),dict(body='')]:
            message, saved = preview(**change)
            self.assertIsNone(saved)
            self.assertNotIn('Review', message)
        framed = '<guduu_email_draft>```json\n' + json.dumps(draft) + '\n```</guduu_email_draft>'
        self.assertEqual(ctx.local_draft(framed, request, [file])[1]['body'], 'Preview')

    def test_send_prompts_are_the_ones_the_privacy_gateway_admits(self):
        # The gateway (Sovereign AI egress.chat_authority) refuses any other system prompt before
        # dispatch, so every main AI message fails. Changing a prompt needs its digest registered
        # in the deployed gateway first. Production 2026-12-20 broke because only this side changed.
        for prompt, digest in (
                (ctx.PROMPT, 'cd0481b765782c3c557556eed140e50a13f2abaf643923b3d4b627a3d7243e87'),
                (ctx.TOOLS_PROMPT, '26a89ae85ced091beac9ee22f225ab7dc1171fb6c50563e2deaba61f2dd4f42f'),
                (main_chat_send.PROMPT, '7a0c481412e1aee1e779f1b786ed42bb24023ee33da18bc21bc63bb203bbd18c'),
                (goal_evidence_transport.PROMPT, '24e8959e17ebe6d434556bddc2f9be70a16665f78a9d93ccfa9799f73cdb6d58')):
            self.assertEqual(hashlib.sha256(prompt.encode()).hexdigest(), digest)

    def test_both_send_prompts_ask_for_the_reply_layout(self):
        from guduu_personal.context.reply_format import REPLY_FORMAT
        for prompt in (ctx.PROMPT, ctx.TOOLS_PROMPT):
            self.assertEqual(prompt.count(REPLY_FORMAT), 1)
            self.assertIn('output only <guduu:needs-context>', prompt)
            self.assertIn('plain-text body', prompt)

    def test_a_message_without_context_is_sent_as_the_owner_wrote_it(self):
        history = [{'role':'system','content':''}, {'role':'user','content':'a'}, {'role':'assistant','content':'b'}]
        for text in ('你好', '{"request":"typed by the owner"}'):
            messages, bindings = ctx.build([*history, {'role':'user','content':text}], [], [])
            self.assertEqual(messages, [{'role':'system','content':ctx.PROMPT}, *history[1:], {'role':'user','content':text}])
            self.assertEqual(bindings, [])
            self.assertEqual(main_chat_send._request_text(messages), text)

    def test_any_context_keeps_the_envelope(self):
        note = dict(id='m', content='Likes tea')
        file = dict(id='a'*32, name='note.txt', size=6, digest='b'*64, original=True, kind='text')
        for text, files, rows in [('hello', [file], []), ('hello', [], [note]), ('write to a@example.invalid', [], [])]:
            messages, _ = ctx.build([{}, {'content':text}], files, rows)
            envelope = json.loads(messages[-1]['content'])
            self.assertEqual(set(envelope), {'request','selected_files','recipient_options','attachable_files','private_memories'})
            self.assertEqual(main_chat_send._request_text(messages), envelope['request'])
        self.assertNotIn('a@example.invalid', messages[-1]['content'])
        self.assertIn('its request field is what the user wrote', ctx.PROMPT)

    def test_selected_image_reference_is_exact_and_scoped(self):
        img = dict(id='a'*32,kind='image',name='sample.jpg',width=8,height=8,
                   image='data:image/jpeg;base64,'+base64.b64encode(b'selected').decode())
        messages,binding = ctx.build([{'role':'system','content':''},{'role':'user','content':'read'}],[img],[])
        request = dict(messages=messages,model='fixture')
        with self.assertRaises(RuntimeError):
            media.references(request)
        token = ctx._media.set(binding)
        try:
            packet = media.references(request)
            self.assertNotIn(img['image'],json.dumps(packet))
            self.assertEqual(media.materialize(packet,packet), request)
            altered=json.loads(json.dumps(packet))
            altered['messages'][-1]['content'][1]['sha256']='b'*64
            with self.assertRaisesRegex(RuntimeError,'CHANGED'):
                media.materialize(altered,packet)
        finally:
            ctx._media.reset(token)
        with self.assertRaises(RuntimeError):
            media.materialize(packet,packet)
