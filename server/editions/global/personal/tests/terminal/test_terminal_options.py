# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
from pathlib import Path
from unittest.mock import patch
from test_local_coding import LocalDecisions, Rejected
from guduu_personal.terminal import terminal_options
from guduu_personal.terminal import local_coding

class TerminalOptionsTests(LocalDecisions):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'PERSONAL_TERMINAL_CATALOG':''}))
        self.app.membership_projection=lambda c,a:{'available':123}


    def test_empty_catalog_and_separate_balance(self):
        result=terminal_options.handle(self.app,'owner',dict(action='terminal_options',revision='a'*32))['terminal_options']
        self.assertEqual(result['subscription_available'],123)
        self.assertEqual(result['premium']['available'],0)
        self.assertFalse(result['premium']['purchase_enabled'])
        self.assertEqual([m['id'] for m in result['models']],['auto'])

    def test_no_actor_or_amount_from_client(self):
        for extra in ({'actor':'other'},{'amount':1000}):
            with self.assertRaises(Rejected):terminal_options.handle(self.app,'owner',dict(action='model_addon_status',revision='a'*32,**extra))
        with self.assertRaises(Rejected):terminal_options.handle(self.app,'owner',dict(action='model_addon_status',revision='d'*32))

    def test_checkout_always_closed(self):
        with self.assertRaises(Rejected) as caught:terminal_options.handle(self.app,'owner',dict(action='model_addon_checkout',revision='a'*32))
        self.assertEqual(caught.exception.code,'MODEL_ADDON_PURCHASE_UNAVAILABLE')

    def test_wallet_actor_isolation(self):
        with self.app.database() as c:
            terminal_options.balance(c,'owner')
            c.execute('INSERT INTO personal_model_addon_accounts VALUES(?,?,?,?)',('owner',7000000,1000000,2000000))
            self.assertEqual(terminal_options.balance(c,'owner')['available'],7)
            self.assertEqual(terminal_options.balance(c,'other')['available'],0)

    def test_selected_model_bound_to_request(self):
        rev,_=terminal_options.catalog()
        self.body['selection']={'model':'auto','source':'subscription','catalog_revision':rev}
        result=local_coding.generate(self.app,'owner',self.body)
        self.assertEqual(result['local_coding']['state'],'succeeded')
        self.assertEqual(self.app.model_settings.call_args.kwargs['terminal_model'],'auto')
        del self.body['selection']
        with self.assertRaises(Rejected):local_coding.generate(self.app,'owner',self.body)

    def test_catalog_change_premium_and_spoof_rejected_before_model(self):
        p=Path(self.temp.name)/'catalog.json'
        p.write_text(json.dumps([dict(id='advanced',label='Advanced',source='premium',enabled=True,rate_note='Configured rate')]))
        with patch.dict(os.environ,{'PERSONAL_TERMINAL_CATALOG':str(p)}):
            rev,_=terminal_options.catalog()
            for v in [dict(model='advanced',source='premium',catalog_revision=rev),dict(model='advanced',source='subscription',catalog_revision=rev),dict(model='auto',source='subscription',catalog_revision='0'*64)]:
                self.body['selection']=v
                with self.assertRaises(Rejected):local_coding.generate(self.app,'owner',self.body)
        self.post.assert_not_called()

class TerminalRoutingTests(__import__('unittest').TestCase):
    def setUp(self):
        import ast
        from types import SimpleNamespace
        from unittest.mock import Mock
        self.route=Mock(return_value={'model':'signed-model','actual_model':'general-model','model_id':'chosen','revision':'r'})
        self.ns={'apple_sandbox_usage':SimpleNamespace(enabled=lambda actor:False),'task_routing':__import__('task_routing'),'development_tokens':SimpleNamespace(enabled=lambda *a:False),'node_mode':__import__('guduu_personal.accounts.node_mode', fromlist=['__name__']),'task_budget':SimpleNamespace(enabled=lambda:True),'free_allowance':SimpleNamespace(is_free=lambda *a:False),'ROOT':Path('.'),'WEEKLY_USAGE':False,'stripe_billing':SimpleNamespace(enabled=lambda:False),'model_access':SimpleNamespace(consent=lambda a:False,enabled=lambda:True,pool=lambda m:'opus' if m=='premium-model' else 'general',authorize=Mock(),UsageError=ValueError),'platform_settings':lambda *a:{'model':'platform'},'platform_request':self.route,'Rejected':Rejected,'usage_journal':lambda source:object()}
        from guduu_personal.models.routing import bind_model_settings
        routing_host = SimpleNamespace(**self.ns)
        routing_host.model_settings = bind_model_settings(routing_host)
        self.ns['model_settings'] = routing_host.model_settings
    def test_manual_choice_survives_unified_budget_override(self):
        self.ns['model_settings']('owner',{},'request',task='task',purpose='dialogue',terminal_model='chosen')
        routing=self.route.call_args.args[2]
        self.assertEqual(routing['mode'],'manual');self.assertEqual(routing['model_id'],'chosen');self.assertEqual(routing['allowed_pools'],['general'])
    def test_generation_tiers_require_explicit_private_dialogue_entry(self):
        account = {'source': 'platform'}
        self.ns['model_settings']('owner', account, 'request', task='task', purpose='dialogue')
        self.assertNotIn('generation_profile', self.route.call_args.args[2])
        self.ns['model_settings']('owner', account, 'request', task='task', purpose='dialogue', private_dialogue=True)
        self.assertEqual(self.route.call_args.args[2]['generation_profile'], 'private_dialogue')
        self.ns['model_settings']('owner', account, 'request', task='task', purpose='dialogue', terminal_model='chosen', private_dialogue=True)
        self.assertNotIn('generation_profile', self.route.call_args.args[2])
        self.ns['model_settings']('owner', account, 'request', task='task', purpose='channel-mention', private_dialogue=True)
        self.assertNotIn('generation_profile', self.route.call_args.args[2])

    def test_provider_cannot_silently_substitute_model(self):
        self.route.return_value['model_id']='other'
        with self.assertRaises(Rejected):self.ns['model_settings']('owner',{},'request',task='task',purpose='dialogue',terminal_model='chosen')
    def test_subscription_cannot_dispatch_premium_model(self):
        self.route.return_value['actual_model']='premium-model'
        with self.assertRaises(Rejected):self.ns['model_settings']('owner',{},'request',task='task',purpose='dialogue',terminal_model='chosen')

