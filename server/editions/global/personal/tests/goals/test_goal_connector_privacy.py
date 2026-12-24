# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
from unittest.mock import patch

import httpx
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_connector_privacy as privacy
import test_goal_automation as fixture


class GoalConnectorTests(unittest.TestCase):
    tearDown = fixture.GoalAutomation.tearDown
    create = fixture.GoalAutomation.create
    approve = fixture.GoalAutomation.approve

    def setUp(self):
        fixture.GoalAutomation.setUp(self)
        self.app.ROOT = '/node'
        self.create()
        with patch.object(privacy.privacy_boundary, 'required', return_value=False):
            self.approve()
        row, grant = flow.grant(self.app, self.c, 'owner', self.goal)
        step = next(iter(grant['bindings']))
        op = {'name':'notion.search','arguments':{'query':'QA'},'acceptance':'read_ready'}
        self.work = dict(actor='owner',goal=self.goal,step=step,grant_id=row['id'],id='test-run',poll=False,data={'operation':op,'plan':grant['plan']})
        self.payload = privacy.payload(op)
        self.url = privacy.TARGETS[op['name']]
        self.headers = {'authorization':'Bearer fixture','cookie':'discard'}
        self.card = dict(id='read',digest='digest',envelope=dict(target=self.url,payload=self.payload))
        grant.update(connector_cards={step:{'read':self.card}},connector_device={'device':'paired'})
        self.c.execute('UPDATE personal_goal_grants SET document=?',(self.app.seal('owner','goal-grant:'+self.goal,grant),))
        self.c.execute('INSERT INTO personal_goal_runs VALUES(?,?,?,?,?,?,?,?)',('owner','test-run',self.goal,step,row['id'],'dispatching',0,self.app.seal('owner','goal-run:test-run',self.work['data'])))
        self.app.account = lambda c,a: {'enabled':True,'notion_connection':{'access_token':'fixture'}}
        self.check = patch.object(privacy.privacy_pairing,'check_current').start()
        self.addCleanup(patch.stopall)

    def send(self, **changes):
        args = dict(method='POST',url=self.url,json=self.payload['body'],headers=self.headers)
        with privacy.reading(self.app,self.work):
            return privacy.protect(httpx.Request(**dict(args,**changes)))

    def test_scoped_read_checks_pairing_and_drops_unapproved_headers(self):
        with patch.object(privacy.privacy_boundary,'gateway',return_value=dict(id='read',digest='digest',payload=self.payload)):
            result = self.send()
        self.assertNotIn('cookie', result.headers)
        self.assertEqual(json.loads(result.content), self.payload['body'])
        self.assertEqual(self.check.call_count, 2)
        self.assertIsNone(privacy.protect(result))

    def test_changed_target_payload_token_and_revoked_grant_block_before_consume(self):
        with patch.object(privacy.privacy_boundary,'gateway') as gateway:
            for delta in (dict(url=self.url+'?extra=x'),dict(json={'query':'other'}),dict(headers={'authorization':'Bearer other'})):
                with self.assertRaises(ValueError):self.send(**delta)
            self.c.execute('UPDATE personal_goal_grants SET enabled=0')
            with self.assertRaises(ValueError):self.send()
            gateway.assert_not_called()

    def test_revoked_device_and_mismatched_receipt_block_transport(self):
        with patch.object(privacy.privacy_boundary,'gateway',return_value=dict(id='other',digest='digest',payload=self.payload)):
            with self.assertRaises(ValueError):self.send()
            self.check.side_effect = RuntimeError('PRIVACY_DEVICE_REVOKED')
            with self.assertRaisesRegex(RuntimeError,'REVOKED'):self.send()

    def test_prepare_creates_separate_read_and_refresh_receipts_without_credentials(self):
        import hashlib
        device = dict(device='phone',generation='generation',binding='actor-node')
        doc = self.app.seal('owner','origin',{'goal_source_device':device})
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('owner','origin','thread','succeeded',0,doc))
        steps = [dict(id='one',operation=self.work['data']['operation']),
                 dict(id='two',operation=dict(name='dropbox.list',arguments={'path':'/QA'}))]
        prepared = []
        def gateway(action, body):
            if action == 'approve':
                return {'approved':True}
            self.assertEqual(action,'prepare')
            prepared.append(body)
            digest=hashlib.sha256(json.dumps(body['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            return dict(body,id=str(len(prepared)),digest=digest,expires_at=600,cloud_sent=False,review_required=True)
        with patch.object(privacy.privacy_boundary,'required',return_value=True), patch.object(privacy.privacy_boundary,'gateway',gateway):
            auth = privacy.prepare(self.app,self.c,'owner',dict(thread='thread',source_turn='origin'),steps,'grant')
        self.assertEqual(auth['connector_device'],device)
        self.assertEqual([body['payload']['operation'] for body in prepared],['notion.search','notion.refresh','dropbox.list','dropbox.refresh'])
        self.assertNotEqual(prepared[0]['scope'],prepared[2]['scope'])
        self.assertNotIn('Bearer',json.dumps(auth))
        self.check.assert_called_once_with(self.app,self.c,'owner',device)

    def test_renewal_rebuilds_only_exact_current_provider_credentials(self):
        from unittest.mock import patch
        cfg={'client_id':'testClient','client_secret':'testSecret'}
        conn={'client':'testClient','refresh_token':'testRefresh'}
        fields=dict(grant_type='refresh_token',refresh_token='testRefresh',**cfg)
        with patch('guduu_personal.connectors.dropbox_connection.config',return_value=cfg):
            req=httpx.Request('POST',privacy.REFRESH['dropbox'],data=fields,headers={'cookie':'ignore'})
            rebuilt=privacy.renewal_request(req,'dropbox',conn)
            self.assertNotIn('cookie',rebuilt.headers)
            self.assertEqual(set(rebuilt.content.split(b'&')),set(req.content.split(b'&')))
            changed=httpx.Request('POST',privacy.REFRESH['dropbox'],data=dict(fields,scope='extra'))
            with self.assertRaises(ValueError):privacy.renewal_request(changed,'dropbox',conn)

    def test_dynamic_arguments_require_new_review(self):
        with self.assertRaises(ValueError):
            privacy.payload({'name':'dropbox.list','inputs':{'path':{}},'arguments':{'path':''}})
        self.assertEqual(privacy.payload({'name':'dropbox.list','arguments':{'path':'/'}})['body']['path'],'')

class EvidenceTests(unittest.TestCase):
    def test_malformed_attribution_fails_closed(self):
        from guduu_personal.goals.goal_evidence_transport import attributed_answer
        refs = {'S1':'first-receipt','S2':'second-receipt'}
        base = dict(summary='verified', evidence_ids=['S2','S1'], followups=[])
        self.assertEqual(json.loads(attributed_answer(json.dumps(base),refs))['evidence_ids'],list(reversed(list(refs.values()))))
        for overrides in (dict(extra=True),dict(evidence_ids=['S3','S1']),dict(evidence_ids=['S1','S1']),
                          dict(evidence_ids=['S2']),dict(followups=['run another search'])):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                attributed_answer(json.dumps(dict(base,**overrides)), refs)

    def test_only_receipt_metadata_passes_through_metered_transport(self):
        from guduu_personal.goals import goal_evidence_transport as evidence
        slots = []
        settings = dict(endpoint='https://node.invalid',model='ticket',_meter=object())
        receipt = dict(operation='dropbox.list',id='a'*32,result={'items':[{'title':'QA','path':'private path','id':'private id'}],
                                                                   'cursor':'private cursor','partial':False})
        def post(client, model, *,messages,max_tokens):
            self.assertEqual(model,settings)
            data=json.loads(messages[1]['content'])
            self.assertEqual(data['receipts'][0]['items'],[{'title':'QA'}])
            self.assertNotIn('private',messages[1]['content'])
            body=dict(messages=messages,max_tokens=max_tokens,model='ticket',stream=False)
            slots.append(evidence.authority('https://node.invalid/chat/completions',body))
            self.assertIsNone(evidence.authority('https://other.invalid/chat/completions',body))
            template = data['response_template']
            self.assertEqual(data['receipts'][0]['id'], 'S1')
            self.assertEqual(template['evidence_ids'], ['S1'])
            template['summary'] = 'Verified metadata'
            return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(template)}}]},request=httpx.Request('POST','https://node.invalid'))
        dev=evidence._device.set({'device':'paired'})
        bg=evidence.task_budget.background_scope.set('investigation')
        try:
            with patch.object(evidence,'approved_endpoint',return_value=True), patch.object(evidence.privacy_boundary,'platform_route',return_value=True),patch.object(evidence.usage_transport,'post',post):
                self.assertEqual(json.loads(evidence.answer(settings,[receipt],'QA','child-0'))['evidence_ids'],[receipt['id']])
                self.assertEqual(slots,['child-0'])
                with self.assertRaises(ValueError):evidence.answer(settings,[dict(receipt,operation='gmail.read')],'QA','summary')
        finally:
            evidence._device.reset(dev)
            evidence.task_budget.background_scope.reset(bg)
