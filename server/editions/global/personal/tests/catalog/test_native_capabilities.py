# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
import unittest.mock
from guduu_personal.catalog import native_capabilities as n

def surface():
    return dict(version=2, platform='mac_catalyst', context='12345678-1234-1234-1234-123456789012',
        settings={k:v[0] for k,v in n.V2_SETTINGS.items()},
        features=[dict(id=k,availability=v,ai_access='unavailable' if v=='unavailable' else 'open_on_device',service_state='not_implemented' if v=='planned' else 'unknown') for k,v in n.V2_FEATURES.items()],
        actions=list(n.V2_ACTIONS),last_receipt=None)

class NativeCapabilities(unittest.TestCase):
    def test_mac_local_navigation_is_not_a_wire_feature(self):
        value = surface()
        self.assertEqual(len(n.clean(value)['features']), 41)
        value['features'].append(dict(id='sovereign_local', availability='requires_user_selection',
                                     ai_access='open_on_device', service_state='unknown'))
        with self.assertRaisesRegex(ValueError, 'INVALID_CLIENT_SURFACE'):
            n.clean(value)

    def test_server_completion_with_unsupported_card_for_same_goal(self):
        def card(ident, status):
            payload = dict(intent='app.goal_update', params=dict(id=ident, mode='state', status=status))
            return '```guduu-action\n' + json.dumps(payload) + '\n```'
        decision = dict(action='complete', id='one')
        def pending(reply):
            return n.pending_goal_action(reply, {'version': 3}, goal_decision=decision)
        self.assertFalse(pending(card('one', 'completed')))
        self.assertTrue(pending(card('two', 'completed')))
        self.assertTrue(pending(card('one', 'completed') + '\n' + card('one', 'paused')))
        self.assertTrue(n.pending_goal_action(card('one', 'completed'), {'version': 3}))

    def test_resume_card_uses_only_matching_planner_snapshot(self):
        surface = dict(context='device', actions=['app.goal_update'])
        goal = dict(id='one', revision='after-pause', status='paused')
        decision = dict(goal, action='resume')
        params = dict(context='device', id='one', revision='before-pause', mode='state', status='active')
        def card(fields):
            return '```guduu-action\n' + json.dumps(dict(intent='app.goal_update', params=fields)) + '\n```'
        def bind(fields, plan=decision):
            return n.bind_goal_state_card(card(fields), surface, plan, [goal])
        self.assertEqual(bind(params), card(dict(params, revision='after-pause')))
        for plan in (None, dict(decision, action='configure')):
            self.assertEqual(bind(params, plan), card(dict(params, revision='after-pause')))
            self.assertEqual(bind(dict(params, status='paused'), plan), card(dict(params, status='paused')))
        for patch in [dict(id='two'), dict(context='old-device'), dict(status='paused'), dict(extra=True)]:
            changed = dict(params, **patch)
            self.assertEqual(bind(changed), card(changed))
        self.assertEqual(bind(params, dict(decision, revision='other')), card(params))

    def test_platforms(self):
        for platform in ('ios','ipados','mac_catalyst'):
            value=surface();value['platform']=platform
            self.assertEqual(n.clean(value),value)
    def test_legacy_connector_label_is_normalized_without_granting_access(self):
        value=surface();row=next(v for v in value['features'] if v['id']=='connectors')
        row.update(availability='planned',service_state='not_implemented')
        actual=next(v for v in n.clean(value)['features'] if v['id']=='connectors')
        self.assertEqual(actual['availability'],'requires_connection')
        self.assertEqual(actual['service_state'],'unknown')
    def test_gray_catalog_cannot_claim_execution(self):
        for change in ({'availability':'available'},{'ai_access':'execute'},{'service_state':'ready'}):
            value=surface();next(v for v in value['features'] if v['id']=='skills').update(change)
            with self.assertRaises(ValueError):n.clean(value)
    def test_injected_fields_and_unknown_features(self):
        for mutation in ('duplicate','missing','unknown','url','tool','context','settings'):
            value=surface()
            if mutation=='duplicate':value['features'][-1]=value['features'][0]
            elif mutation=='missing':value['features'].pop()
            elif mutation=='unknown':value['features'][0]['id']='shell'
            elif mutation=='url':value['url']='http://localhost/'
            elif mutation=='tool':value['actions'].append('app.shell')
            elif mutation=='context':value['context']='injected instructions'
            else:value['settings']['channel_limit']='999'
            with self.assertRaises(ValueError,msg=mutation):n.clean(value)
    def test_ready_status_bounded_to_observed_services(self):
        value=surface();next(v for v in value['features'] if v['id']=='permissions')['service_state']='ready'
        self.assertEqual(n.clean(value),value)
        value['features'][0]['service_state']='ready'
        with self.assertRaises(ValueError):n.clean(value)
    def test_receipt_cannot_smuggle_secrets(self):
        value=surface();value['last_receipt']={'status':'opened','target':'skills'}
        self.assertEqual(n.clean(value),value)
        for receipt in ({'status':'verified','secret':'key'},{'status':'done'},{'status':'verified','setting':'language','value':'arbitrary'}):
            value['last_receipt']=receipt
            with self.assertRaises(ValueError):n.clean(value)
    def test_legacy(self):
        value=dict(version=1,platform='ios',settings=dict(appearance='dark',language='en'),features=[dict(id=k,availability=v[0],ai_access=v[1]) for k,v in n.FEATURES.items()])
        self.assertEqual(n.clean(value),value)
        self.assertIn('ios.set_preference',n.prompt(value));self.assertIsNone(n.clean(None))
    def test_prompt_distinguishes_navigation_and_execution(self):
        for text in ('not an authorization','Opening a page is not saving','user confirms','unknown','app.open','app.ai_update'):
            self.assertIn(text,n.prompt(surface()))
if __name__=='__main__':unittest.main()


class ContextBinding(unittest.TestCase):
    def test_fresh_generated_card_is_bound_without_changing_operation(self):
        import json
        report=surface()
        action={"intent":"app.set_preference","title":"Change sidebar","params":{"context":"old-history-context","setting":"channel_limit","expected":"5","value":"8"}}
        reply="Review first.\n```guduu-action\n"+json.dumps(action)+"\n```"
        bound=n.bind_action_context(reply,report)
        parsed=json.loads(bound.split("```guduu-action\n")[1].split("```")[0])
        self.assertEqual(parsed['params'].pop('context'), report['context'])
        action['params'].pop('context')
        self.assertEqual(parsed,action)
        self.assertTrue(bound.startswith('Review first.'))
    def test_legacy_invalid_unknown_and_multiple_cards_not_rebound(self):
        for reply in ['plain reply','```guduu-action\nnot json\n```','```guduu-action\n{"intent":"shell","title":"x","params":{}}\n```']:
            self.assertEqual(n.bind_action_context(reply,surface()),reply)
        reply='```guduu-action\n{"intent":"app.open","title":"Open","params":{"context":"old","target":"settings"}}\n```'
        self.assertEqual(n.bind_action_context(reply,{'version':1}),reply)
        self.assertEqual(n.bind_action_context(reply,None),reply)
        self.assertEqual(n.bind_action_context(reply+reply,surface()),reply+reply)

class SharedReceipt(unittest.TestCase):
    def setUp(self):
        import sqlite3, types, json
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,created REAL,document TEXT)')
        class Rejected(Exception):
            def __init__(self,code,status=400):self.code=code;self.status=status
        self.service=types.SimpleNamespace(database=lambda:self.db,unseal=lambda a,k,v:json.loads(v),seal=lambda a,k,v:json.dumps(v),Rejected=Rejected)
        self.doc={'reply':'Please confirm.\n```guduu-action\n'+json.dumps({'intent':'app.set_preference','title':'Set','params':{'context':'fresh','setting':'appearance','value':'light','expected':'dark'}})+'\n```'}
        self.db.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('owner','turn','thread','succeeded',0,json.dumps(self.doc)))
        self.db.commit()
        self.body=dict(action='native_action_receipt',thread='thread',turn='turn',context='fresh',intent='app.set_preference',status='verified',platform='ipados',consent=True)
    def test_receipt_is_shared_idempotent_and_removes_old_client_confirm(self):
        import json
        first=n.action_receipt(self.service,'owner',self.body)
        self.assertEqual(first,n.action_receipt(self.service,'owner',self.body))
        doc=json.loads(self.db.execute('SELECT document FROM turns').fetchone()[0])
        self.assertIn('```guduu-action',doc['reply'])
        shared=n.receipt_reply(doc)
        self.assertNotIn('```guduu-action',shared);self.assertIn('iPad',shared);self.assertIn('其他設備不會跟隨修改',shared)
    def test_wrong_account_turn_context_intent_status_or_extra_data_rejected(self):
        for actor,changes in [('other',{}),('owner',{'thread':'other'}),('owner',{'context':'old'}),('owner',{'intent':'app.account_name'}),('owner',{'status':'opened'}),('owner',{'secret':'x'})]:
            with self.assertRaises(self.service.Rejected):n.action_receipt(self.service,actor,dict(self.body,**changes))
        self.assertNotIn('native_action_receipt',self.db.execute('SELECT document FROM turns').fetchone()[0])
    def test_non_object_proposal_or_params_is_action_changed(self):
        for card in ['[1, 2]', '"text"', '{"intent":"app.set_preference","params":["fresh"]}',
                     '{"intent":"app.set_preference","params":"fresh"}']:
            self.db.execute('UPDATE turns SET document=?', (json.dumps({'reply': 'Confirm.\n```guduu-action\n' + card + '\n```'}),))
            with self.subTest(card=card), self.assertRaises(self.service.Rejected) as error:
                n.action_receipt(self.service, 'owner', self.body)
            self.assertEqual(error.exception.code, 'ACTION_CHANGED')
    def test_terminal_receipt_cannot_be_changed(self):
        n.action_receipt(self.service,'owner',self.body)
        with self.assertRaises(self.service.Rejected):n.action_receipt(self.service,'owner',dict(self.body,status='dismissed'))


class ReceiptProvenance(unittest.TestCase):
    def test_model_cannot_emit_reserved_device_receipt(self):
        reply = 'Please confirm:\n\n設備回執：已在 iPad 已執行並核對。'
        result = n.bind_action_context(reply, surface())
        self.assertNotIn('設備回執', result)
        self.assertIn('尚未執行', result)
    def test_history_uses_original_proposal_and_scopes_real_receipt(self):
        original = '```guduu-action\n{"intent":"app.open"}\n```'
        turn = dict(reply='設備回執：已執行', native_action_reply=original,
                    native_action_receipt=dict(status='opened',platform='ipados'))
        result = n.history_reply(turn)
        self.assertIn(original,result)
        self.assertNotIn('設備回執',result)
        self.assertIn('prior turn only',result)
        self.assertEqual(n.history_reply(dict(reply='ordinary')), 'ordinary')

class GoalActionVersioning(unittest.TestCase):
    def test_only_v3_advertises_goal_write(self):
        legacy=surface()
        self.assertNotIn('app.goal_update',n.prompt(legacy))
        legacy['actions'].append('app.goal_update')
        with self.assertRaises(ValueError):n.clean(legacy)
        legacy['version']=3;legacy['permissions']={k:'unknown' for k in ('microphone','speech','notifications')}
        self.assertEqual(n.clean(legacy),legacy)
        self.assertIn('app.goal_update',n.prompt(legacy))
        legacy['actions'].append('app.shell')
        with self.assertRaises(ValueError):n.clean(legacy)

    def test_goal_card_context_bound_only_for_capable_client(self):
        import json
        report=surface()
        action=dict(intent='app.goal_update',title='Pause goal',params=dict(context='old',id='idea',revision='rev',mode='state',status='paused'))
        reply='```guduu-action\n'+json.dumps(action)+'\n```'
        self.assertEqual(n.bind_action_context(reply,report),reply)
        report.update(version=3,actions=list(n.V3_ACTIONS),permissions={k:'unknown' for k in ('microphone','speech','notifications')})
        bound=n.bind_action_context(reply,n.clean(report))
        parsed=json.loads(bound.split('\n')[1])
        self.assertEqual(parsed['params']['context'],report['context'])
        self.assertEqual(parsed['params']['revision'],'rev')
        self.assertEqual(parsed['params']['status'],'paused')


class SystemPermissionContext(unittest.TestCase):
    def test_v3_permissions_are_bounded_and_do_not_grant_execution(self):
        report=surface();report.update(version=3,actions=list(n.V3_ACTIONS),permissions=dict(microphone='denied',speech='restricted',notifications='authorized'))
        self.assertEqual(n.clean(report),report)
        self.assertIn('not connector grants or verified push delivery',n.prompt(report))
        for permissions in ({},dict(report['permissions'],shell='authorized'),dict(report['permissions'],microphone='provisional'),dict(report['permissions'],notifications=True)):
            with self.assertRaises(ValueError):n.clean(dict(report,permissions=permissions))
        with self.assertRaises(ValueError):n.clean(dict(surface(),permissions=report['permissions']))

    def test_pending_goal_card_suppresses_implicit_write_only_in_v3(self):
        reply='```guduu-action\n{"intent":"app.goal_update","params":{}}\n```'
        self.assertTrue(n.pending_goal_action(reply,{'version':3}))
        self.assertFalse(n.pending_goal_action(reply,surface()))
        self.assertFalse(n.pending_goal_action('```guduu-action\ninvalid\n```',{'version':3}))


class IdeaActionVersioning(unittest.TestCase):
    def test_optional_actions_preserve_old_clients_and_bind_only_advertised_actions(self):
        import json
        report=surface();report.update(version=3,actions=list(n.V3_ACTIONS),permissions={k:'unknown' for k in ('microphone','speech','notifications')})
        self.assertEqual(n.clean(report),report)
        self.assertNotIn('app.idea_delete',n.prompt(report))
        action=dict(intent='app.idea_delete',title='Delete idea',params=dict(context='old',id='idea',revision='revision'))
        reply='```guduu-action\n'+json.dumps(action)+'\n```'
        self.assertEqual(n.bind_action_context(reply,report),reply)
        report['actions']+=list(n.IDEA_ACTIONS)
        self.assertEqual(n.clean(report),report)
        self.assertIn('never a direct write',n.prompt(report))
        self.assertTrue(n.pending_idea_action(reply,report))
        self.assertFalse(n.pending_idea_action('ordinary reply',report))
        self.assertIn(report['context'],n.bind_action_context(reply,report))
        report['actions'].append('app.shell')
        with self.assertRaises(ValueError):n.clean(report)

class CombinedCardNegotiation(unittest.TestCase):
    def test_feature_and_write_cards_survive_combined_surface(self):
        for extra in ((), n.FEATURE_ACTIONS, n.WRITE_ACTIONS, n.FEATURE_ACTIONS+n.WRITE_ACTIONS):
            value=surface();value['version']=3
            value['permissions']={k:'unknown' for k in ('microphone','speech','notifications')}
            value['actions']=list(n.V3_ACTIONS+n.IDEA_ACTIONS+extra)
            clean=n.clean(value)
            self.assertEqual(clean['actions'],value['actions'])
            prompt=n.prompt(clean)
            if n.FEATURE_ACTIONS[0] in extra:self.assertIn(n.FEATURE_ACTIONS[0],prompt)
            if n.WRITE_ACTIONS[0] in extra:self.assertIn(n.WRITE_ACTIONS[0],prompt)


class P2PlatformNegotiation(unittest.TestCase):
    def report(self):
        value=surface();value.update(version=3,permissions=dict(microphone='unknown',speech='unknown',notifications='unknown'),
            actions=list(n.V3_ACTIONS+n.IDEA_ACTIONS+n.WRITE_ACTIONS+n.PUBLISH_ACTIONS+n.WORKSPACE_ACTIONS+n.LOCAL_ACTIONS))
        return value
    def test_workspace_and_local_cards_require_client_negotiation(self):
        value=self.report();clean=n.clean(value)
        self.assertIn('calendar.create',n.connector_write_prompt(clean))
        self.assertIn('app.local_file',n.connector_write_prompt(clean))
        value['actions']=list(n.V3_ACTIONS+n.IDEA_ACTIONS+n.WRITE_ACTIONS+n.PUBLISH_ACTIONS)
        self.assertNotIn('calendar.create',n.connector_write_prompt(n.clean(value)))
    def test_mac_report_cannot_be_forged_on_ios_or_without_adapter(self):
        value=self.report();value['actions']+=list(n.MAC_ACTIONS)
        with self.assertRaises(ValueError):n.clean(value)
        value['mac_operations']=dict(version=1,command='app_sandbox',screen='permission_required',input='permission_required')
        self.assertEqual(n.clean(value)['mac_operations']['screen'],'permission_required')
        value['platform']='ios'
        with self.assertRaises(ValueError):n.clean(value)
        value['platform']='mac_catalyst';value['mac_operations']['screen']='bypass'
        with self.assertRaises(ValueError):n.clean(value)


class SkinSetting(unittest.TestCase):
    def report(self):
        value = surface()
        value.update(version=3, permissions=dict(microphone='unknown', speech='unknown', notifications='unknown'),
                     actions=list(n.V3_ACTIONS))
        return value

    def test_older_clients_without_skin_stay_valid(self):
        self.assertNotIn('skin', n.clean(self.report())['settings'])

    def test_skin_is_reported_and_bounded(self):
        value = self.report()
        value['settings']['skin'] = 'l'
        self.assertEqual(n.clean(value)['settings']['skin'], 'l')
        value['settings']['skin'] = 'neon'
        with self.assertRaisesRegex(ValueError, 'INVALID_CLIENT_SURFACE'):
            n.clean(value)
        value['settings']['skin'] = 1
        with self.assertRaisesRegex(ValueError, 'INVALID_CLIENT_SURFACE'):
            n.clean(value)

    def test_skin_receipt_is_accepted_only_for_known_values(self):
        value = self.report()
        value['settings']['skin'] = 'classic'
        value['last_receipt'] = dict(status='verified', setting='skin', value='classic')
        self.assertEqual(n.clean(value)['settings']['skin'], 'classic')
        value['last_receipt']['value'] = 'neon'
        with self.assertRaisesRegex(ValueError, 'INVALID_CLIENT_SURFACE'):
            n.clean(value)

    def test_prompt_names_the_skins(self):
        value = self.report()
        value['settings']['skin'] = 'j'
        self.assertIn('skin(j/l/classic)', n.prompt(n.clean(value)))


class ChannelActionNegotiation(unittest.TestCase):
    def report(self, extra=()):
        value = surface()
        value.update(version=3, permissions=dict(microphone='unknown', speech='unknown', notifications='unknown'),
                     actions=list(n.V3_ACTIONS + n.IDEA_ACTIONS + tuple(extra) + n.CHANNEL_ACTIONS),
                     channels=dict(version=1, items=[dict(room='!mine:guduu.co', name='Trip', delete=True),
                                                     dict(room='!team:guduu.co', name='Team', delete=False)]))
        return value

    def test_channels_are_reported_only_with_channel_actions(self):
        for extra in ((), n.FEATURE_ACTIONS + n.WRITE_ACTIONS):
            value = self.report(extra)
            clean = n.clean(value)
            self.assertEqual(clean['channels'], value['channels'])
            self.assertEqual(clean['actions'], value['actions'])
            prompt = n.prompt(clean)
            self.assertIn('!mine:guduu.co', prompt)
        older = self.report()
        older['actions'] = older['actions'][:-2]
        with self.assertRaises(ValueError): n.clean(older)
        del older['channels']
        self.assertNotIn('channels', n.clean(older))
        missing = self.report(); del missing['channels']
        with self.assertRaises(ValueError): n.clean(missing)
        without_ideas = self.report(); without_ideas['actions'] = list(n.V3_ACTIONS + n.CHANNEL_ACTIONS)
        with self.assertRaises(ValueError): n.clean(without_ideas)
        legacy = surface(); legacy['actions'] += list(n.CHANNEL_ACTIONS); legacy['channels'] = self.report()['channels']
        with self.assertRaises(ValueError): n.clean(legacy)

    def test_channel_list_is_bounded(self):
        def items(*rows):
            value = self.report(); value['channels']['items'] = list(rows); return value
        good = dict(room='!a:guduu.co', name='A', delete=False)
        for bad in (dict(good, room='a:guduu.co'), dict(good, room='!a/b'), dict(good, name=''), dict(good, name='x' * 81),
                    dict(good, delete='yes'), dict(good, creator='@me'), dict(good, room='!' + 'a' * 255)):
            with self.assertRaises(ValueError): n.clean(items(bad))
        with self.assertRaises(ValueError): n.clean(items(good, good))
        with self.assertRaises(ValueError): n.clean(items(*[dict(good, room='!%d:x' % i) for i in range(n.CHANNEL_LIMIT + 1)]))
        self.assertEqual(len(n.clean(items(*[dict(good, room='!%d:x' % i) for i in range(n.CHANNEL_LIMIT)]))['channels']['items']), n.CHANNEL_LIMIT)
        value = self.report(); value['channels']['version'] = 2
        with self.assertRaises(ValueError): n.clean(value)

    def test_channel_cards_bind_context_and_accept_receipts(self):
        clean = n.clean(self.report())
        action = dict(intent='app.channel_delete', title='Delete', params=dict(context='old', room='!mine:guduu.co', name='Trip'))
        reply = '```guduu-action\n' + json.dumps(action) + '\n```'
        self.assertIn(clean['context'], n.bind_action_context(reply, clean))
        self.assertTrue(n.pending_idea_action(reply, clean))
        self.assertIn('cannot be undone', n.channel_action_prompt(clean))
        self.assertEqual(n.channel_action_prompt(surface()), '')

    def test_launch_policy_without_channel_actions_hides_the_list(self):
        from guduu_personal.catalog import launch_policy
        clean = n.clean(self.report())
        with unittest.mock.patch.object(launch_policy, 'policy', return_value={'native_actions': list(n.V3_ACTIONS + n.IDEA_ACTIONS), 'capabilities': ['device.' + k for k in n.V2_FEATURES]}):
            prompt = n.prompt(clean)
        self.assertNotIn('!mine:guduu.co', prompt)
        self.assertNotIn('prepare_channel_leave', prompt)


class ExternalActionNegotiation(unittest.TestCase):
    def report(self):
        value = surface()
        value.update(version=3, permissions=dict(microphone='unknown', speech='unknown', notifications='unknown'),
                     actions=list(n.V3_ACTIONS + n.IDEA_ACTIONS + n.CHANNEL_ACTIONS + n.EXTERNAL_ACTIONS),
                     channels=dict(version=1, items=[dict(room='!mine:guduu.co', name='Trip', delete=True)]),
                     external=dict(version=1, items=[dict(room='!ext:home.example', name='Bob · far.example', peer='@bob:far.example')]))
        return value

    def test_external_list_comes_only_after_the_channel_actions(self):
        value = self.report()
        clean = n.clean(value)
        self.assertEqual(clean['external'], value['external'])
        self.assertEqual(clean['actions'], value['actions'])
        self.assertEqual(clean['channels'], value['channels'])
        prompt = n.prompt(clean)
        self.assertIn('@bob:far.example', prompt)
        self.assertIn('EXTERNAL CONVERSATIONS', prompt)
        self.assertIn('cannot be withdrawn', n.external_action_prompt(clean))
        no_channels = self.report(); no_channels['actions'] = list(n.V3_ACTIONS + n.IDEA_ACTIONS + n.EXTERNAL_ACTIONS); del no_channels['channels']
        with self.assertRaises(ValueError): n.clean(no_channels)
        missing = self.report(); del missing['external']
        with self.assertRaises(ValueError): n.clean(missing)
        stray = self.report(); stray['actions'] = stray['actions'][:-2]
        with self.assertRaises(ValueError): n.clean(stray)
        older = self.report(); older['actions'] = older['actions'][:-2]; del older['external']
        self.assertNotIn('external', n.clean(older))
        self.assertEqual(n.external_action_prompt(n.clean(older)), '')

    def test_external_list_is_bounded(self):
        def items(*rows):
            value = self.report(); value['external']['items'] = list(rows); return value
        good = dict(room='!a:x', name='A', peer='@a:far.example')
        for bad in (dict(good, room='a:x'), dict(good, name=''), dict(good, name='x' * 81), dict(good, peer='bob'),
                    dict(good, peer='@Bob:far.example'), dict(good, peer='@a:far example'), dict(good, server='far.example')):
            with self.assertRaises(ValueError): n.clean(items(bad))
        with self.assertRaises(ValueError): n.clean(items(good, good))
        with self.assertRaises(ValueError): n.clean(items(*[dict(good, room='!%d:x' % i) for i in range(n.EXTERNAL_LIMIT + 1)]))

    def test_external_cards_bind_context_and_accept_receipts(self):
        clean = n.clean(self.report())
        action = dict(intent='app.external_start', title='Start', params=dict(context='old', user='@bob:far.example'))
        reply = '```guduu-action\n' + json.dumps(action) + '\n```'
        self.assertIn(clean['context'], n.bind_action_context(reply, clean))
        self.assertTrue(n.pending_idea_action(reply, clean))

    def test_launch_policy_without_external_actions_hides_the_list(self):
        from guduu_personal.catalog import launch_policy
        clean = n.clean(self.report())
        allowed = list(n.V3_ACTIONS + n.IDEA_ACTIONS + n.CHANNEL_ACTIONS)
        with unittest.mock.patch.object(launch_policy, 'policy', return_value={'native_actions': allowed, 'capabilities': ['device.' + k for k in n.V2_FEATURES]}):
            prompt = n.prompt(clean)
        self.assertNotIn('@bob:far.example', prompt)
        self.assertIn('!mine:guduu.co', prompt)
