# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Discovery never executes operations or exposes account credentials."""
import json
import unittest
from unittest.mock import patch
from guduu_personal.catalog import capability_catalog as catalog
from guduu_personal.connectors import google_connection
import test_sessions as fixture
service=fixture.service

class Catalog(unittest.TestCase):
    def test_compact_rows_preserve_all_projected_fields_and_recovery_actions(self):
        view = catalog.project({'enabled': True})
        selected = {'gmail.read', 'goal_heartbeat'}
        text = catalog.prompt(view, compact=True, selected=selected)
        table = json.loads(text[text.index('{"columns":'):])
        common = ('id', 'purpose', 'state', 'reason', 'execution', 'entry', 'recovery', 'cost')
        extra = ('limits', 'verification', 'arguments')
        expected = [{k: item[k] for k in common + (extra if item['id'] in selected else ()) if k in item}
                    for item in view['items'] if not item['id'].startswith(('device.', 'planned.'))]
        decoded = []
        for row in table['rows']:
            item = {k: v for k, v in zip(table['columns'], row) if v is not None}
            for field, choices in table['values_by_column'].items():
                if field in item:
                    item[field] = choices[item[field]]
            decoded.append(item)
        self.assertEqual(decoded, expected)
        packed = json.dumps(table, ensure_ascii=False, separators=(',', ':'))
        original = json.dumps(expected, ensure_ascii=False, separators=(',', ':'))
        self.assertLess(len(packed), len(original))

    def test_registered_goal_operations_have_complete_descriptors(self):
        view=catalog.project({'enabled':True})
        by_id={v['id']:v for v in view['items']}
        self.assertEqual(len(by_id),len(view['items']))
        for key,spec in catalog.goal_operations.CATALOG.items():
            item=by_id[key]
            self.assertEqual(item['arguments'],spec['fields'])
            self.assertEqual(item['acceptance'],['review',spec['predicate']])
            for field in ('purpose','entry','execution','verification','limits','cost','authority','network_health'):self.assertTrue(item[field])
        self.assertEqual(by_id['cloud.command']['state'],'requires_preflight')
        self.assertEqual(by_id['device.appearance']['state'],'device_required')
    def test_google_connection_is_not_mail_permission_and_no_secrets_leak(self):
        account={'enabled':True,'key':'SECRET_MODEL','google_connection':{'client':'client','refresh_token':'SECRET_REFRESH','scopes':[google_connection.SCOPE],'email':'private@example.invalid'}}
        with patch.object(google_connection,'config',return_value={'client_id':'client','client_secret':'SECRET_CLIENT'}):
            value=catalog.project(account);items={v['id']:v for v in value['items']}
            self.assertEqual(items['gmail.read']['state'],'permission_required')
            self.assertEqual(items['gmail.read']['recovery']['action'],'google_gmail_start')
            self.assertEqual(items['google.youtube']['state'],'available')
            account['google_connection']['scopes'].append(google_connection.GMAIL_SCOPE)
            self.assertEqual(next(v for v in catalog.project(account)['items'] if v['id']=='gmail.read')['state'],'available')
        for forbidden in ('SECRET_','private@example.invalid'):self.assertNotIn(forbidden,json.dumps(value))
    def test_gateway_catalog_uses_enforcement_configuration_without_dispatch(self):
        from guduu_personal.privacy import privacy_boundary
        from guduu_personal.privacy import privacy_mode
        for required, declared, expected in (
                (False, False, 'not_enabled'), (False, True, 'not_enabled'),
                (True, False, 'not_configured'), (True, True, 'configured_not_verified')):
            with self.subTest(required=required, declared=declared), \
                    patch.object(privacy_mode, 'setting', return_value='1' if required else '0'), \
                    patch.object(privacy_mode, 'bridge_file', return_value='/private/SECRET_TOKEN' if declared else None), \
                    patch.object(privacy_boundary, '_token') as token, \
                    patch.object(privacy_boundary, 'gateway') as gateway:
                item=next(v for v in catalog.project({'enabled':True})['items'] if v['id']=='privacy.local_gateway')
                self.assertEqual(item['state'], expected)
                self.assertEqual(item['enforcement_required'], required)
                self.assertEqual(item['gateway_configuration_declared'], declared)
                self.assertEqual(item['network_health'], 'not_probed')
                self.assertEqual(item['actions'], [])
                self.assertFalse(item['complete_payload_verified'])
                self.assertFalse(item['remote_mac_tunnel'])
                self.assertNotIn('SECRET_TOKEN', json.dumps(item))
                token.assert_not_called()
                gateway.assert_not_called()

    def test_gateway_catalog_does_not_trust_account_supplied_configuration(self):
        from guduu_personal.privacy import privacy_mode
        with patch.object(privacy_mode, 'setting', return_value='0'), \
                patch.object(privacy_mode, 'bridge_file', return_value=None):
            account={'enabled':True, 'privacy_required':True, 'gateway_configured':True}
            item=next(v for v in catalog.project(account)['items'] if v['id']=='privacy.local_gateway')
            self.assertEqual(item['state'], 'not_enabled')
            self.assertFalse(item['enforcement_required'])

    def test_cloud_targets_are_owned_bounded_and_not_reported_online(self):
        value=catalog.project({'enabled':True,'coding_workspaces':[{'id':'a'*32,'access_token':'PRIVATE','paused_at_event':'event'},{'id':'b'*32}]})
        item=next(v for v in value['items'] if v['id']=='cloud.command')
        self.assertEqual(item['targets'],[{'workspace':'a'*32,'state':'paused'},{'workspace':'b'*32,'state':'requires_preflight'}])
        self.assertNotIn('PRIVATE',json.dumps(value))
    def test_planned_connectors_are_never_presented_as_callable(self):
        rows=[v for v in catalog.project({'enabled':True})['items'] if v['id'].startswith('planned.')]
        self.assertGreater(len(rows),40)
        self.assertTrue(all(v['state']=='not_implemented' and v['execution']=='unavailable' and not v['actions'] for v in rows))
    def test_discovery_does_not_read_provider_or_run_cloud(self):
        with patch.object(catalog.goal_operations,'run') as run,patch.object(google_connection,'gmail_read') as read:
            catalog.project({'enabled':True});run.assert_not_called();read.assert_not_called()
    def test_disabled_account_cannot_advertise_execution_readiness(self):
        self.assertTrue(all(v['state']=='account_disabled' for v in catalog.project({'enabled':False})['items']))
    def test_all_native_screens_are_covered_without_forged_device_receipts(self):
        ids={v['id'] for v in catalog.project({'enabled':True})['items']}
        self.assertTrue({'device.'+k for k in catalog.native_capabilities.V2_FEATURES}<=ids)

class CatalogAPI(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):fixture.Sessions.setUp(self)
    def test_read_without_mutation_revision_and_filter_unknown_ids(self):
        initial=self.state()
        result=self.call({'action':'capability_catalog','ids':['goals','gmail.read']})
        self.assertEqual(result.status_code,200)
        self.assertEqual({v['id'] for v in result.json['capability_catalog']['items']},{'goals','gmail.read'})
        self.assertEqual(self.state()['revision'],initial['revision'])
        self.assertEqual(self.call({'action':'capability_catalog','ids':['invented.run']}).status_code,404)
        self.assertEqual(self.call({'action':'capability_catalog','ids':'gmail.read'}).status_code,400)
        self.assertEqual(self.call({'action':'capability_catalog','actor':'other'}).status_code,400)
    def test_model_selection_and_reply_receive_catalogue(self):
        first=self.state();received=[]
        def choose(*args,**kw):
            self.assertEqual(kw['capabilities']['version'],1)
            return service.conversation_judgment.fallback()
        async def generate(*args,**kw):received.append(kw['cooperation_prompt']);return 'Capabilities checked',{}
        with patch.object(service.conversation_judgment,'choose',side_effect=choose),patch.object(service,'generate',generate):
            result=self.call(dict(action='send',revision=first['revision'],thread=first['thread'],id='c'*32,text='What can you do?',consent=True))
        self.assertEqual(result.status_code,200)
        self.assertIn('AUTHORITATIVE CAPABILITY CATALOG',received[0]);self.assertIn('gmail.read',received[0])
        self.assertIn('not a successful remote read',received[0])

class ProductFeatureGuide(unittest.TestCase):
    def test_review_inventory_matches_registered_capabilities(self):
        import feature_inventory
        self.assertEqual(feature_inventory.REFERENCE.read_text(encoding='utf-8'), feature_inventory.render())

    def test_model_receives_packaged_skill_and_current_scope(self):
        initial = catalog.project({'enabled': True})
        for compact in (True, False):
            prompt = catalog.prompt(initial, compact=compact)
            self.assertIn(catalog.feature_guide(), prompt)
            self.assertIn('"gmail.read"' if compact else '"id":"gmail.read"', prompt)
            self.assertNotIn('## Device surfaces', prompt)
