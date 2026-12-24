# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import copy
import unittest
from unittest.mock import patch,Mock
import test_authorized_read_tools as fixture
from guduu_personal.connectors import connector_tools as connectors
import judgment_schema
from guduu_personal.context import conversation_connections
from guduu_personal.connectors import google_connection
from guduu_personal.connectors import notion_connection
from guduu_personal.connectors import slack_connection
from guduu_personal.billing import task_budget

service=fixture.service

class Reads(fixture.HistoryTools):
    def reader(self):
        reader=super().reader();reader.connector_services={'gmail','notion','slack'};return reader

    def test_status_request_cannot_read_and_provider_arguments_cannot_select_owner(self):
        reader=self.reader();reader.connector_services=set()
        with patch.object(google_connection,'gmail_read') as read:
            with self.assertRaisesRegex(ValueError,'EXPLICIT_READ_REQUEST'):reader.connection_read({'service':'gmail'})
        read.assert_not_called()
        with service.app.test_request_context():tools=reader.tools({'connector_services':['gmail']})
        tool=next(t for t in tools if t.name=='connector_read')
        with self.assertRaises(ValueError):tool.validate({'service':'gmail','actor':'other'})

    def test_main_ai_chooses_reads_among_connected_granted_services_only(self):
        reader=super().reader();reader.doc['main_ai_tools']=True
        with patch.object(connectors,'readable',return_value=['calendar','gmail']):
            with service.app.test_request_context():tools=reader.tools({'connector_services':[]})
        tool=next(t for t in tools if t.name=='connector_read')
        self.assertIn('you choose which',tool.description)
        self.assertEqual(reader.connector_services,{'calendar','gmail'})
        with patch.object(notion_connection,'read') as read:
            with self.assertRaisesRegex(ValueError,'EXPLICIT_READ_REQUEST'):reader.connection_read({'service':'notion'})
        read.assert_not_called()

    def test_other_turns_still_read_only_explicitly_requested_services(self):
        reader=super().reader()
        with patch.object(connectors,'readable',side_effect=AssertionError('not consulted')):
            with service.app.test_request_context():tools=reader.tools({'connector_services':['gmail']})
        tool=next(t for t in tools if t.name=='connector_read')
        self.assertIn('explicitly requested',tool.description)
        self.assertEqual(reader.connector_services,{'gmail'})

    def test_readable_needs_a_read_grant_and_a_released_service(self):
        states={'google':{'gmail_readable':True,'calendar_readable':False},'notion':{'readable':True},'x':{},'dropbox':None,'slack':{'readable':False}}
        with patch.object(connectors.capability_catalog,'connections',return_value=states):
            self.assertEqual(connectors.readable({}),['gmail','notion'])

    def test_provider_read_is_checkpointed_and_scope_revocation_blocks_reuse(self):
        reader=self.reader();state={'generation':'g','scope':{'gmail_readable':True}}
        with patch.object(service,'identify',return_value='one'),patch.object(connectors,'binding',return_value=state),patch.object(google_connection,'gmail_read',return_value={'status':'ready','items':[{'subject':'Fixture'}]}) as read:
            result=reader.connection_read({'service':'gmail'})
            self.assertEqual(self.reader().connection_read({'service':'gmail'}),result)
            read.assert_called_once_with(service,'one')
        with patch.object(connectors,'binding',return_value={'generation':'g','scope':{'gmail_readable':False}}):
            with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):self.reader().connection_read({'service':'gmail'})

    def test_notions_details_need_prior_index_and_authorization_is_rechecked(self):
        reader=self.reader();identifier='a'*8+'-'+'b'*4+'-'+'c'*4+'-'+'d'*4+'-'+'e'*12
        state={'generation':'g','scope':{'readable':True}}
        with patch.object(connectors,'binding',return_value=state),patch.object(notion_connection,'read',side_effect=[{'status':'ready','items':[{'id':identifier,'title':'Page'}]},{'status':'ready','items':[{'text':'Content'}]}]) as read,patch.object(notion_connection,'access',return_value=('fixture-token','g')),patch.object(notion_connection,'call',return_value={'id':identifier,'archived':False}) as access,patch.object(service,'identify',return_value='one'):
            with self.assertRaisesRegex(ValueError,'ID_NOT_IN'):reader.connection_read({'service':'notion','id':identifier})
            reader.connection_read({'service':'notion'})
            reader.connection_read({'service':'notion','id':identifier})
            reader.check();self.assertTrue(access.called);self.assertEqual(read.call_count,2)
            access.return_value={'archived':True}
            with self.assertRaisesRegex(RuntimeError,'SOURCE_REMOVED'):reader.check()

    def test_permission_only_diagnostics_defer_provider_reads(self):
        with service.database() as c:account=service.account(c,'one')
        with patch.object(google_connection,'gmail_read') as read:
            text,cards=conversation_connections.prepare(service,'one',account,'gmail',defer_reads=True)
        read.assert_not_called();self.assertIn('disconnected',text)
        self.assertEqual(cards[0]['status'],'disconnected')

class Contracts(unittest.TestCase):
    def test_optional_read_scope_is_strict_and_malformed_scope_does_not_drop_route(self):
        base={'intent':'reply','task_type':'general','difficulty':'standard'}
        self.assertEqual(connectors.requested({**base,'read_services':['notion'],'connection':'gmail'}),['gmail','notion'])
        self.assertNotIn('read_services',judgment_schema.normalize({**base,'read_services':['gmail','send_mail']}))
        self.assertTrue(judgment_schema.valid({**base,'read_services':['gmail','youtube']}))

    def test_refresh_and_cache_do_not_invalidate_budget_but_consent_does(self):
        original={'enabled':True,'model_access_revision':'m','google_connection':{'generation':'g','scopes':['gmail'],'access_token':'a','refresh_token':'r','expires':1}}
        changed=copy.deepcopy(original);changed['google_connection'].update(access_token='new',refresh_token='new-refresh',expires=2,cache={'items':['observed']})
        self.assertEqual(task_budget.account_fingerprint(original),task_budget.account_fingerprint(changed))
        for key,value in [('generation','new'),('scopes',[]),('reauth',True),('access_token','')]:
            revoked=copy.deepcopy(changed);revoked['google_connection'][key]=value
            self.assertNotEqual(task_budget.account_fingerprint(original),task_budget.account_fingerprint(revoked))
        changed['model_access_revision']='revoked'
        self.assertNotEqual(task_budget.account_fingerprint(original),task_budget.account_fingerprint(changed))

class ChatRouting(fixture.HistoryTools):
    def test_local_only_attachment_is_rejected_before_judgment(self):
        state = self.state()
        files = [{"local_only": True, "kind": "text", "text": "private fixture"}]
        with patch.object(service.attachments, "selected", return_value=files), \
                patch.object(service.conversation_judgment, "choose") as judge, \
                patch.object(service, "generate") as generate:
            response = self.call(dict(action="send", revision=state["revision"],
                                      thread=state["thread"], id="a"*32,
                                      text="Analyze this attachment", consent=True))
        self.assertEqual(response.status_code, 409)
        self.assertIn("LOCAL_PRIVACY_REVIEW_REQUIRED", response.get_data(as_text=True))
        judge.assert_not_called()
        generate.assert_not_called()

    def test_explicit_single_connector_read_is_delivered_through_saved_task(self):
        from guduu_personal.connectors import connection_tasks
        state=self.state()
        async def generate(settings,*args,**kwargs):
            self.assertIn('Fixture channel',json.dumps(settings.get('_connector_evidence')))
            self.assertNotIn('connector_read',[t.name for t in settings.get('_read_tools',[])])
            evidence = settings['_connector_evidence']
            return 'Read the requested subscription list.<guduu_task_delivery>' + json.dumps({'status':'delivered','evidence_ids':[e['id'] for e in evidence.get('items',[]) if e.get('id')]}) + '</guduu_task_delivery>',{}
        choice={'intent':'reply','task_type':'general','difficulty':'standard','connection':'none','read_services':['youtube']}
        cfg={'endpoint':'unused','key':'fixture','model':'fixture','_optional_dispatch':('tools',),'_step_settings':lambda:{}}
        with patch.object(connection_tasks.adapters,'state',return_value={'readable':True,'configured':True}),patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'model_settings',side_effect=lambda *a,**k:dict(cfg)),patch.object(service,'generate',generate),patch.object(google_connection,'read',return_value={'status':'ready','items':[{'title':'Fixture channel'}]}) as read:
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='Read my YouTube subscriptions',consent=True))
        self.assertEqual(response.json['turns'][0]['status'],'succeeded')
        task=response.json['turns'][0]['connection_task']
        self.assertEqual(task['state'],'completed')
        self.assertEqual(task['service'],'youtube')
        read.assert_called_once()

    def test_status_only_request_has_no_connector_read_even_if_name_is_in_text(self):
        state=self.state()
        async def generate(settings,*args,**kwargs):
            self.assertNotIn('connector_read',[t.name for t in settings['_read_tools']]);return 'Permission state only.',{}
        choice={'intent':'reply','task_type':'general','difficulty':'standard','connection':'google_status','read_services':[]}
        cfg={'endpoint':'unused','key':'fixture','model':'fixture','_optional_dispatch':('tools',),'_step_settings':lambda:{}}
        with patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'model_settings',side_effect=lambda *a,**k:dict(cfg)),patch.object(service,'generate',generate),patch.object(google_connection,'gmail_read') as read,patch.object(notion_connection,'context') as eager:
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='Check Gmail and Notion permissions only. Do not read any data.',consent=True))
        self.assertEqual(response.json['turns'][0]['status'],'succeeded');read.assert_not_called();eager.assert_not_called()
