# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-isolated HTTP fixtures; no real provider, notification or model calls."""
import time
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.catalog import feature_cards
from guduu_personal.goals import goal_notifications
from guduu_personal.goals import goal_followup

class FeatureCards(unittest.TestCase):
    def setUp(self):
        fixture.Sessions.setUp(self)
        with fixture.service.database() as c:
            c.execute('DELETE FROM library_collections')
    call=fixture.Sessions.call
    def read(self,feature,actor='one'):
        return self.call({'action':'feature_card_state','revision':'','feature':feature},actor=actor).json['feature_state']
    def apply(self,state,command,**extra):
        return self.call({'action':'feature_card_apply','revision':'','token':state['token'],'command':command,'consent':True,**extra})
    def test_library_create_rename_delete_preserves_source_and_stale_rejected(self):
        before=self.read('library');create={'operation':'folder_create','name':'Research'}
        result=self.apply(before,create);self.assertEqual(result.status_code,200)
        current=result.json['feature_state'];folder=current['value']['folders'][0]['id']
        self.assertEqual(self.apply(before,create).status_code,409)
        renamed=self.apply(current,{'operation':'folder_rename','id':folder,'name':'Work'}).json['feature_state']
        self.assertEqual(renamed['value']['folders'][0]['name'],'Work')
        deleted=self.apply(renamed,{'operation':'folder_delete','id':folder})
        self.assertEqual(deleted.status_code,200);self.assertEqual(deleted.json['feature_state']['value']['folders'],[])
    def test_invalid_unconfirmed_and_foreign_token_do_not_mutate(self):
        initial=self.read('library');other=self.read('library','two')
        command={'operation':'folder_create','name':'Research'}
        for change in ({'consent':False},{'consent':1},{'token':other['token']},{'extra':True}):
            self.assertNotEqual(self.apply(initial,command,**change).status_code,200)
        self.assertNotEqual(self.apply(initial,{'operation':'shell','command':'anything'}).status_code,200)
        self.assertEqual(self.read('library'),initial)
    def test_invalid_folder_and_inaccessible_source_do_not_change_library(self):
        initial=self.read('library')
        for command in ({'operation':'folder_create','name':' '},{'operation':'folder_rename','id':'a'*32,'name':'New'},{'operation':'bookmark_set','turn':'a'*32,'folder':''}):
            self.assertNotEqual(self.apply(initial,command).status_code,200)
        self.assertEqual(self.read('library'),initial)
    def test_interest_preferences_and_foreign_owner_isolation(self):
        other=self.read('interests','two');old=self.read('interests')
        result=self.apply(old,{'operation':'interest_preferences','enabled':False})
        self.assertEqual(result.status_code,200)
        self.assertFalse(result.json['feature_state']['value']['enabled'])
        self.assertEqual(self.read('interests','two'),other)
        self.assertEqual(self.apply(old,{'operation':'interest_preferences','enabled':True}).status_code,409)
    def test_tag_card_requires_supported_client_and_real_tag(self):
        import asyncio; import json; from guduu_personal.catalog import feature_proposals
        from test_native_capabilities import surface
        from guduu_personal.catalog import native_capabilities
        raw = surface()
        raw.update(version=3,permissions={k:'unknown' for k in ('microphone','speech','notifications')},
                   actions=list(native_capabilities.V3_ACTIONS + native_capabilities.IDEA_ACTIONS + native_capabilities.FEATURE_ACTIONS))
        raw['interest_tag_controls'] = True
        client = native_capabilities.clean(raw)
        from guduu_personal.execution.tool_protocol import Tool
        state = self.read('interests')
        tags = [dict(id='a'*32,name='Reading',enabled=True,feed=True)]
        self.call(dict(action='personalization_save',revision=state['value']['revision'],section='personal',value=tags))
        reader = Tool('feature_state','Read state',{'feature':{'description':'Feature','required':True}},lambda args:self.read(args['feature']))
        command = dict(operation='interest_tag_feed',section='personal',id=tags[0]['id'],enabled=False)
        prepare = lambda surface, cmd: asyncio.run(feature_proposals.Session([reader],surface).prepare({'command':json.dumps(cmd)}))
        card = prepare(client,command)
        self.assertFalse(card['executed'])
        self.assertEqual(card['card']['params']['token'],self.read('interests')['token'])
        with self.assertRaises(ValueError):
            prepare(client,dict(command,id='b'*32))
        with self.assertRaises(ValueError):
            prepare(dict(client,interest_tag_controls=False),command)

    def test_single_tag_chat_controls_preserve_siblings_and_discovery(self):
        before = self.read('interests')['value']
        tags = [dict(id=letter*32,name=name,enabled=True,feed=True)
                for letter,name in [('a','Accessibility'),('b','Reading')]]
        saved = self.call(dict(action='personalization_save',revision=before['revision'],section='personal',value=tags))
        self.assertEqual(saved.status_code,200)
        for op, key in [('interest_tag_feed','feed'),('interest_tag_enabled','enabled')]:
            for enabled in [False, True]:
                state = self.read('interests')
                command = dict(operation=op,section='personal',id=tags[0]['id'],enabled=enabled)
                self.assertNotEqual(self.apply(state,command,consent=False).status_code,200)
                self.assertEqual(self.read('interests'),state)
                response = self.apply(state,command)
                self.assertEqual(response.status_code,200)
                tags[0][key] = enabled
                updated = self.read('interests')['value']
                self.assertEqual(updated['profile']['personal'],tags)
                self.assertEqual(updated['enabled'],before['enabled'])
                self.assertEqual(self.apply(state,command).status_code,409)

    def test_prepared_interest_card_uses_real_http_state_without_applying(self):
        import asyncio; import json; from guduu_personal.catalog import feature_proposals
        from guduu_personal.execution.tool_protocol import Tool
        before=self.read('interests');other=self.read('interests','two')
        reader=Tool('feature_state','Read owner state',{'feature':{'description':'Feature','required':True}},lambda args:self.read(args['feature']))
        session=feature_proposals.Session([reader],dict(version=3,context='device',actions=['app.feature_update']))
        prepared=asyncio.run(session.prepare({'command':json.dumps(dict(operation='interest_preferences',enabled=False))}))
        params=prepared['card']['params']
        self.assertEqual(params['token'],before['token'])
        self.assertEqual(self.read('interests'),before)
        self.assertEqual(self.read('interests','two'),other)
        declined=self.apply(before,params['command'],consent=False)
        self.assertNotEqual(declined.status_code,200)
        self.assertEqual(self.read('interests'),before)
        accepted=self.apply(before,params['command'])
        self.assertEqual(accepted.status_code,200)
        self.assertFalse(self.read('interests')['value']['enabled'])
        self.assertEqual(self.read('interests','two'),other)
        self.assertEqual(self.apply(before,params['command']).status_code,409)

    def test_reminder_schedule_preserves_delivery_and_requires_valid_timezone(self):
        old=self.read('reminders');settings={k:old['value']['schedule'][k] for k in goal_followup.DEFAULT_SETTINGS}
        settings.update(enabled=True,hour=12,quiet_start=22,quiet_end=7,timezone='UTC')
        result=self.apply(old,{'operation':'goal_schedule','settings':settings})
        self.assertEqual(result.status_code,200)
        current=result.json['feature_state'];self.assertEqual(current['value']['delivery'],old['value']['delivery'])
        settings['timezone']='invalid'
        self.assertNotEqual(self.apply(current,{'operation':'goal_schedule','settings':settings}).status_code,200)
    def test_delivery_does_not_invent_destination_or_send(self):
        old=self.read('reminders')
        with patch.object(goal_notifications,'tick') as send:
            self.assertEqual(self.apply(old,{'operation':'goal_delivery','enabled':True}).status_code,409)
            result=self.apply(old,{'operation':'goal_delivery','enabled':False})
            self.assertEqual(result.status_code,200);send.assert_not_called()
    def test_account_change_between_read_and_write_rejects(self):
        old=self.read('interests');original=feature_cards.read
        def changed(app,actor,feature):
            value=original(app,actor,feature)
            with app.database() as c:
                a=app.account(c,actor);a['revision']='changed';app.save(c,actor,a)
            return value
        with patch.object(feature_cards,'read',side_effect=changed):
            self.assertEqual(self.apply(old,{'operation':'interest_preferences','enabled':False}).status_code,409)
    def test_read_snapshot_invalidates_after_write(self):
        from guduu_personal.search import authorized_read_tools as reads
        old=self.read('library');self.apply(old,{'operation':'folder_create','name':'Research'})
        with fixture.service.database() as c:
            self.assertFalse(reads.fresh(fixture.service,c,'one',fixture.service.account(c,'one'),{'f':{'feature_snapshot':old}}))

    def test_feature_protocol_is_negotiated_and_blocks_speculative_goal_creation(self):
        import json
        from guduu_personal.catalog import native_capabilities as native
        from test_native_capabilities import surface
        report=surface()
        self.assertNotIn('app.feature_update',native.prompt(report))
        report.update(version=3,actions=list(native.V3_ACTIONS+native.IDEA_ACTIONS+native.FEATURE_ACTIONS),permissions={'microphone':'not_determined','speech':'not_determined','notifications':'not_determined'})
        # Reuse the exact OS permission values accepted by the native protocol.
        report['permissions']={'microphone':'unknown','speech':'unknown','notifications':'unknown'}
        parsed=native.clean(report)
        self.assertIn('feature_state',native.prompt(parsed))
        action={'intent':'app.feature_update','title':'Review','params':{'context':report['context'],'token':'a'*64,'command':{'operation':'folder_create','name':'Research'}}}
        self.assertTrue(native.pending_idea_action('```guduu-action\n'+json.dumps(action)+'\n```',report))

    def test_library_concurrent_change_between_read_and_write_preserves_newer_state(self):
        old=self.read('library');original=feature_cards.read
        def changed(app,actor,feature):
            snapshot=original(app,actor,feature)
            feature_cards.library.handle(app,actor,{'action':'personal_library_collection','revision':snapshot['value']['revision'],'mode':'write','folders':[{'id':'f'*32,'name':'Concurrent'}],'bookmarks':[]})
            return snapshot
        with patch.object(feature_cards,'read',side_effect=changed):
            self.assertEqual(self.apply(old,{'operation':'folder_create','name':'Lost'}).status_code,409)
        self.assertEqual(self.read('library')['value']['folders'],[{'id':'f'*32,'name':'Concurrent'}])

    def test_inaccessible_saved_bookmark_is_not_silently_dropped(self):
        app=fixture.service
        with app.database() as c:
            document={'folders':[],'bookmarks':[{'turn':'a'*32,'folder':''}]}
            c.execute('INSERT OR REPLACE INTO library_collections VALUES (?,?,?)',('one','retained',app.seal('one',feature_cards.library.KIND,document)))
        before=self.read('library')
        self.assertEqual(before['value']['inaccessible_bookmarks'],1)
        self.assertEqual(self.apply(before,{'operation':'folder_create','name':'Research'}).status_code,409)
        with app.database() as c:
            row=c.execute('SELECT document FROM library_collections WHERE actor=?',('one',)).fetchone()
            self.assertEqual(app.unseal('one',feature_cards.library.KIND,row['document']),document)

    def test_interest_accept_and_reject_read_back_actual_profile(self):
        app=fixture.service
        with app.database() as c:
            a=app.account(c,'one')
            a['feed_interest_discovery']={'enabled':True,'suggestions':[{'id':'a'*32,'name':'Animation','reason':'Requested','evidence':'Animation','created':time.time()}]}
            app.save(c,'one',a)
        result=self.apply(self.read('interests'),{'operation':'interest_accept','id':'a'*32,'name':'Character animation'})
        self.assertEqual(result.status_code,200)
        profile=result.json['feature_state']['value']['profile']
        self.assertEqual(profile['personal'][0]['name'],'Character animation')
        tag=profile['personal'][0]['id']
        with app.database() as c:
            a=app.account(c,'one');a['feed_interest_discovery']['learned']=[{'id':'b'*32,'tag_id':tag,'name':'Character animation','reason':'Requested','evidence':'Animation'}];app.save(c,'one',a)
        result=self.apply(self.read('interests'),{'operation':'interest_reject','id':'b'*32})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['feature_state']['value']['profile']['personal'],[])

    def test_post_write_concurrent_change_never_claims_verified_result(self):
        old=self.read('library');original=feature_cards.read;calls=[]
        def changed(app,actor,feature):
            calls.append(feature)
            if len(calls)==2:
                with app.database() as c:c.execute('UPDATE library_collections SET revision=? WHERE actor=?',('concurrent',actor))
            return original(app,actor,feature)
        with patch.object(feature_cards,'read',side_effect=changed):
            result=self.apply(old,{'operation':'folder_create','name':'Research'})
        self.assertEqual(result.status_code,409)
        self.assertNotIn('feature_receipt',result.json)
        self.assertEqual(len(self.read('library')['value']['folders']),1)

class ExtendedFeatureCards(unittest.TestCase):
    setUp=FeatureCards.setUp
    call=FeatureCards.call
    read=FeatureCards.read
    apply=FeatureCards.apply
    def test_skill_save_toggle_remove_and_source_isolation(self):
        other=self.read('skills','two');old=self.read('skills')
        command={'operation':'skill_save','id':'','name':'Fixture skill','description':'Fixture description','content':'Only summarize explicitly supplied text.','enabled':True}
        result=self.apply(old,command);self.assertEqual(result.status_code,200)
        current=result.json['feature_state'];item=next(v for v in current['value']['items'] if v['name']=='Fixture skill')
        toggled=self.apply(current,{'operation':'skill_toggle','id':item['id'],'enabled':False})
        self.assertEqual(toggled.status_code,200)
        removed=self.apply(toggled.json['feature_state'],{'operation':'skill_remove','id':item['id']})
        self.assertEqual(removed.status_code,200)
        self.assertFalse(any(v['id']==item['id'] for v in removed.json['feature_state']['value']['items']))
        self.assertEqual(self.read('skills','two'),other)
        self.assertEqual(self.apply(old,command).status_code,409)
    def test_builtin_cannot_be_removed_and_auto_requires_consent(self):
        old=self.read('skills')
        self.assertNotEqual(self.apply(old,{'operation':'skill_remove','id':'inbox-triage'}).status_code,200)
        self.assertEqual(self.apply(old,{'operation':'skill_auto','enabled':False},consent=False).status_code,400)
        result=self.apply(old,{'operation':'skill_auto','enabled':False})
        self.assertEqual(result.status_code,200);self.assertFalse(result.json['feature_state']['value']['auto'])
    def test_history_preference_and_replanning_budget_gate(self):
        old=self.read('reasoning')
        result=self.apply(old,{'operation':'history_recall_settings','enabled':True})
        self.assertEqual(result.status_code,200);self.assertTrue(result.json['feature_state']['value']['history']['enabled'])
        current=result.json['feature_state']
        with patch.object(fixture.service,'metering_available',return_value=False):
            blocked=self.apply(current,{'operation':'goal_reasoning_settings','enabled':True})
        self.assertEqual(blocked.status_code,409);self.assertEqual(self.read('reasoning'),current)
        with patch.object(fixture.service,'metering_available',return_value=True):
            enabled=self.apply(current,{'operation':'goal_reasoning_settings','enabled':True})
        self.assertEqual(enabled.status_code,200)
        self.assertTrue(enabled.json['feature_state']['value']['replanning']['enabled'])
    def test_extended_cards_negotiate_without_breaking_older_clients(self):
        from guduu_personal.catalog import native_capabilities as native
        from test_native_capabilities import surface
        report=surface();report.update(version=3,permissions={k:'unknown' for k in ('microphone','speech','notifications')})
        report['actions']=list(native.V3_ACTIONS+native.IDEA_ACTIONS+native.FEATURE_ACTIONS)
        self.assertNotIn('"skill_save":',native.prompt(native.clean(report)))
        report['actions']=list(native.V3_ACTIONS+native.IDEA_ACTIONS+native.FEATURE_ACTIONS+native.MANAGE_ACTIONS+native.WRITE_ACTIONS)
        self.assertIn('"skill_save":',native.prompt(native.clean(report)))

    def test_history_enable_cannot_mutate_when_parent_preference_disabled(self):
        app=fixture.service
        with app.database() as c:
            a=app.account(c,'one');a['suggestions_enabled']=False;app.save(c,'one',a)
        before=self.read('reasoning')
        result=self.apply(before,{'operation':'history_recall_settings','enabled':True})
        self.assertEqual(result.status_code,409)
        self.assertEqual(self.read('reasoning'),before)

    def test_skill_install_failure_never_reports_saved_and_exact_package_can_install(self):
        from guduu_personal.catalog import skill_discovery as discovery
        old=self.read('skills');item=old['value']['installable'][0]
        command={'operation':'skill_install','id':item['id']}
        with patch.object(discovery,'package',side_effect=discovery.Unavailable('Fixture unavailable')):
            failed=self.apply(old,command)
        self.assertEqual(failed.status_code,409)
        self.assertNotIn('feature_receipt',failed.json)
        self.assertEqual(self.read('skills'),old)
        package=dict(id=item['id'],name=item['name'],description=item['description'],content='Fixture instructions',enabled=True,source='github',missing=item['missing'],version=1,updated=time.time(),provenance=item,license_text='Fixture license')
        with patch.object(discovery,'package',return_value=package):result=self.apply(old,command)
        self.assertEqual(result.status_code,200)
        self.assertTrue(any(v['id']==item['id'] for v in result.json['feature_state']['value']['items']))

    def test_publish_protocol_is_additive_and_blocks_speculative_goal(self):
        from guduu_personal.catalog import native_capabilities as native; import json
        from test_native_capabilities import surface
        report=surface();report.update(version=3,permissions={k:'unknown' for k in ('microphone','speech','notifications')})
        report['actions']=list(native.V3_ACTIONS+native.IDEA_ACTIONS+native.FEATURE_ACTIONS+native.MANAGE_ACTIONS+native.WRITE_ACTIONS+native.PUBLISH_ACTIONS)
        parsed=native.clean(report)
        self.assertIn('notion.append',native.prompt(parsed))
        action={'intent':'app.connector_publish','title':'Append','params':{'context':report['context'],'operation':'notion.append','payload':{'page':'11111111-1111-4111-8111-111111111111','text':'Text'}}}
        self.assertTrue(native.pending_idea_action('```guduu-action\n'+json.dumps(action)+'\n```',report))
        report['actions'].remove('app.connector_write')
        with self.assertRaises(ValueError):native.clean(report)
