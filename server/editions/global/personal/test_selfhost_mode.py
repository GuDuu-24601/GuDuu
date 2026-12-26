# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Standalone configuration, isolation and no implicit Cloud fallback."""
import importlib
import os
import unittest
from unittest.mock import patch
from guduu_personal.accounts import node_mode
import test_sessions as fixtures
service = fixtures.service


class ModePolicyTests(unittest.TestCase):
    def test_invalid_mode_and_mixed_funding_fail_closed(self):
        for env in ({'PERSONAL_NODE_MODE':'unknown'}, {'PERSONAL_NODE_MODE':'selfhost','PERSONAL_UNIFIED_USAGE':'1'}):
            with patch.dict(os.environ, env):
                with self.assertRaises(RuntimeError):importlib.reload(node_mode)
        importlib.reload(node_mode)

    def test_changed_endpoint_cannot_reuse_key(self):
        body=dict(action='settings',revision='r',enabled=True,source='custom',provider='openai',model='test',key='')
        old=dict(provider='openai',provider_endpoint='https://old.invalid/v1',key='old-private')
        with self.assertRaisesRegex(ValueError,'PROVIDER_KEY_REQUIRED'):
            node_mode.custom_settings(body,old,{'openai':'https://new.invalid/v1'})

    def test_arbitrary_user_endpoint_rejected(self):
        body=dict(action='settings',revision='r',enabled=True,source='custom',provider='http://localhost',model='test',key='fixture')
        with self.assertRaises(ValueError):node_mode.custom_settings(body,{},service.PROVIDERS)


class SelfHostedSessions(unittest.TestCase):
    call = fixtures.Sessions.call
    state = fixtures.Sessions.state
    post = fixtures.Sessions.post
    def setUp(self):
        fixtures.Sessions.setUp(self)
        self.mode=patch.object(node_mode,'SELF_HOSTED',True);self.mode.start();self.addCleanup(self.mode.stop)
        self.model.stop();self.config.stop()

    def test_selfhost_configure_read_restart_without_cloud(self):
        with patch.object(service,'platform_settings',side_effect=AssertionError('Cloud accessed')):
            state=self.state();self.assertFalse(state['can_send']);self.assertEqual(state['settings']['source'],'custom')
            state=self.post('settings',state,enabled=True,source='custom',provider='openai',model='test',key='fixture-key').get_json()
            self.assertTrue(state['can_send'])
            with service.database() as c:
                a=service.account(c,'one')
                settings=service.model_settings('one',a,'request',task='task',purpose='dialogue')
                self.assertEqual(settings['endpoint'],'https://api.openai.com/v1')
                self.assertEqual(a['source'],'custom')
            restarted=self.post('restart',state).get_json()
            self.assertTrue(restarted['can_send']);self.assertEqual(restarted['settings']['source'],'custom')
            self.assertNotIn('fixture-key',str(restarted))

    def test_selfhost_provider_change_is_new_context(self):
        state=self.state()
        first=self.post('settings',state,enabled=True,source='custom',provider='openai',model='one',key='fixture').get_json()
        second=self.post('settings',first,enabled=True,source='custom',provider='openai',model='two',key='').get_json()
        self.assertNotEqual(first['thread'],second['thread'])
        old=self.post('select',second,thread=first['thread']).get_json()
        self.assertFalse(old['compatible']);self.assertFalse(old['can_send'])

    def test_selfhost_does_not_enable_platform_settings(self):
        state=self.state();self.assertEqual(self.post('settings',state,enabled=True,source='platform').status_code,400)


    def test_selfhost_premium_model_never_checks_official_entitlement(self):
        state=self.state()
        self.post('settings',state,enabled=True,source='custom',provider='openai',model='claude-opus-4-5',key='fixture')
        with service.database() as c, patch.object(service.model_access,'authorize',side_effect=AssertionError('Cloud entitlement')):
            a=service.account(c,'one')
            settings=service.model_settings('one',a,'request',task='task',purpose='dialogue')
            self.assertEqual(settings['model'],'claude-opus-4-5')
            self.assertNotIn('_meter',settings)

    def test_blank_model_rejected(self):
        state=self.state()
        self.assertEqual(self.post('settings',state,enabled=True,source='custom',provider='openai',model='   ',key='fixture').status_code,400)


from flask import Flask
from guduu_personal.accounts import node_provider, operator_setup


class NodeProviderSessions(unittest.TestCase):
    """The operator's node-wide provider; the App never chooses an API on a self-hosted node."""
    call = fixtures.Sessions.call
    state = fixtures.Sessions.state
    post = fixtures.Sessions.post

    def setUp(self):
        fixtures.Sessions.setUp(self)
        self.mode=patch.object(node_mode,'SELF_HOSTED',True);self.mode.start();self.addCleanup(self.mode.stop)
        self.model.stop();self.config.stop()
        self.clear();self.addCleanup(self.clear)

    def clear(self):
        node_provider.path(service.ROOT).unlink(missing_ok=True); node_provider._cache.clear()

    def configure(self, **value):
        node_provider.store(service, dict(dict(endpoint='http://host.docker.internal:11434/v1', model='qwen3', key=''), **value))

    def settings(self):
        with service.database() as c:
            a=service.account(c,'one')
            return a, service.model_settings('one',a,'request',task='task',purpose='dialogue')

    def test_unconfigured_node_cannot_send(self):
        state=self.state();self.assertFalse(state['can_send'])

    def test_accounts_use_the_node_provider_without_seeing_its_key(self):
        self.configure(endpoint='https://models.example.com/v1', model='example-chat', key='node-secret')
        state=self.state();self.assertTrue(state['can_send'])
        self.assertNotIn('node-secret',str(state))
        with patch.object(service,'platform_settings',side_effect=AssertionError('Cloud accessed')):
            _,settings=self.settings()
        self.assertEqual((settings['endpoint'],settings['model'],settings['key']),('https://models.example.com/v1','example-chat','node-secret'))
        self.assertNotIn('_meter',settings)

    def test_keyless_local_server_sends_a_placeholder(self):
        self.configure()
        self.assertTrue(self.state()['can_send'])
        self.assertEqual(self.settings()[1]['key'],node_provider.NO_KEY)

    def test_changing_the_node_provider_starts_a_new_context(self):
        self.configure(model='one');first=self.state()
        self.assertEqual(self.state()['thread'],first['thread'])
        self.configure(model='two');second=self.state()
        self.assertNotEqual(second['thread'],first['thread']);self.assertTrue(second['can_send'])

    def test_existing_own_provider_is_kept(self):
        state=self.state()
        self.post('settings',state,enabled=True,source='custom',provider='openai',model='own',key='own-key')
        self.configure(model='node-model')
        a,settings=self.settings()
        self.assertEqual((settings['endpoint'],settings['model']),('https://api.openai.com/v1','own'))


class NodeProviderValidation(unittest.TestCase):
    def test_endpoints(self):
        ok={'https://api.openai.com/v1/':'https://api.openai.com/v1','http://127.0.0.1:11434/v1':'http://127.0.0.1:11434/v1',
            'http://192.168.1.20:8000/v1':'http://192.168.1.20:8000/v1','http://host.docker.internal:11434/v1':'http://host.docker.internal:11434/v1'}
        for raw,clean in ok.items():self.assertEqual(node_provider.endpoint(raw),clean)
        for raw,code in (('http://example.com/v1','HTTPS_REQUIRED'),('ftp://x/v1','INVALID_ENDPOINT'),('https://u:p@x/v1','INVALID_ENDPOINT'),
                         ('https://x/v1?a=1','INVALID_ENDPOINT'),('https://x:99999/v1','INVALID_ENDPOINT'),('https://x /v1','INVALID_ENDPOINT')):
            with self.assertRaisesRegex(ValueError,code):node_provider.endpoint(raw)

    def test_empty_key_keeps_the_key_only_for_the_same_endpoint(self):
        current=dict(endpoint='https://api.openai.com/v1',model='a',key='kept')
        self.assertEqual(node_provider.validate(dict(endpoint='https://api.openai.com/v1',model='b',key=''),current)['key'],'kept')
        self.assertEqual(node_provider.validate(dict(endpoint='https://models.example.com/v1',model='b',key=''),current)['key'],'')


class OperatorSetupPage(unittest.TestCase):
    def setUp(self):
        node_provider.path(service.ROOT).unlink(missing_ok=True); node_provider._cache.clear()
        (service.ROOT/operator_setup.FILE).unlink(missing_ok=True)
        self.addCleanup(lambda:(node_provider.path(service.ROOT).unlink(missing_ok=True),node_provider._cache.clear()))
        self.app=Flask('setup-test');self.app.register_blueprint(operator_setup.blueprint(service))
        self.client=self.app.test_client()

    def open(self):
        link=operator_setup.create_link(service.ROOT,service.ORIGIN)
        self.assertTrue(link.startswith(service.ORIGIN+'/personal-ai/setup/start/'))
        path=link[len(service.ORIGIN):]
        response=self.client.get(path);self.assertEqual(response.status_code,303)
        self.assertIn('HttpOnly',response.headers['Set-Cookie']);self.assertIn('SameSite=Strict',response.headers['Set-Cookie'])
        return path

    def test_link_is_single_use_and_required(self):
        self.assertEqual(self.client.get(operator_setup.PAGE).status_code,403)
        path=self.open()
        self.assertEqual(self.client.get(operator_setup.PAGE).status_code,200)
        self.assertEqual(self.app.test_client().get(path).status_code,403)

    def test_save_requires_the_node_origin_and_never_shows_the_key(self):
        self.open()
        form=dict(provider='openai',model='gpt-test',key='operator-secret')
        self.assertEqual(self.client.post(operator_setup.PAGE,data=form).status_code,403)
        self.assertIsNone(node_provider.load(service))
        response=self.client.post(operator_setup.PAGE,data=form,headers={'Origin':service.ORIGIN})
        self.assertEqual(response.status_code,200)
        self.assertNotIn('operator-secret',response.get_data(as_text=True))
        self.assertEqual(node_provider.load(service)['key'],'operator-secret')
        self.assertNotIn('operator-secret',node_provider.path(service.ROOT).read_text())
        bad=self.client.post(operator_setup.PAGE,data=dict(form,provider='custom',endpoint='http://example.com/v1'),headers={'Origin':service.ORIGIN})
        self.assertEqual(bad.status_code,400);self.assertEqual(node_provider.load(service)['endpoint'],'https://api.openai.com/v1')
        self.assertIn("default-src 'none'",response.headers['Content-Security-Policy'])
        # A browser sends the form's Origin only when the referrer policy allows it.
        self.assertEqual(response.headers['Referrer-Policy'],'same-origin')

    def test_presets_and_custom_address(self):
        self.open()
        post=lambda **form:self.client.post(operator_setup.PAGE,data=form,headers={'Origin':service.ORIGIN})
        self.assertEqual(post(provider='ollama',model='qwen3').status_code,200)
        self.assertEqual(node_provider.load(service)['endpoint'],'http://host.docker.internal:11434/v1')
        page=self.client.get(operator_setup.PAGE).get_data(as_text=True)
        self.assertIn('id="p-ollama" value="ollama" checked',page)
        self.assertEqual(post(provider='custom',endpoint='https://models.example/v1',model='m').status_code,200)
        self.assertEqual(node_provider.load(service)['endpoint'],'https://models.example/v1')
        self.assertIn('id="p-custom" value="custom" checked',self.client.get(operator_setup.PAGE).get_data(as_text=True))
        self.assertEqual(post(provider='unknown',model='m').status_code,400)

    def test_page_follows_the_app_languages(self):
        self.open()
        for header,expected in (('zh-CN','模型服務商'),('zh-TW','模型服務商'),('zh-Hans','模型服務商'),('ja','モデルプロバイダー'),
                                ('ko','모델 제공자'),('fr','Model provider')):
            text=self.client.get(operator_setup.PAGE,headers={'Accept-Language':header}).get_data(as_text=True)
            self.assertIn(expected,text,header)

    def test_managed_node_has_no_setup_page(self):
        with service.app.test_client() as client:
            self.assertEqual(client.get(operator_setup.PAGE).status_code,404)
        with self.assertRaises(RuntimeError):service.setup_link()


class OperatorFederationSwitch(unittest.TestCase):
    """The page only leaves a request; the offline helper (federation.py --agent) applies it."""
    def setUp(self):
        import tempfile, json as _json
        self.json=_json
        (service.ROOT/operator_setup.FILE).unlink(missing_ok=True)
        self.folder=__import__('pathlib').Path(tempfile.mkdtemp())
        patcher=patch.dict(os.environ,{'PERSONAL_FEDERATION_DIR':str(self.folder)});patcher.start();self.addCleanup(patcher.stop)
        self.app=Flask('federation-test');self.app.register_blueprint(operator_setup.blueprint(service))
        self.client=self.app.test_client()
        link=operator_setup.create_link(service.ROOT,service.ORIGIN)
        self.assertEqual(self.client.get(link[len(service.ORIGIN):]).status_code,303)

    def status(self,**value):
        base={'version':1,'available':True,'domain':'chat.example','mode':'off','servers':[],'blocked':[],'applied':1}
        (self.folder/'status.json').write_text(self.json.dumps({**base,**value}))

    def post(self,headers=None,**form):
        return self.client.post(operator_setup.FEDERATION,data=form,headers={'Origin':service.ORIGIN} if headers is None else headers)

    def test_hidden_without_the_helper(self):
        self.assertNotIn('/personal-ai/setup/federation',self.client.get(operator_setup.PAGE).get_data(as_text=True))
        self.assertEqual(self.post(mode='open').status_code,409)
        self.status(available=False)
        self.assertNotIn('/personal-ai/setup/federation',self.client.get(operator_setup.PAGE).get_data(as_text=True))
        self.assertEqual(self.post(mode='open').status_code,409)
        self.assertFalse((self.folder/'request.json').exists())

    def test_request_is_left_for_the_helper(self):
        self.status()
        page=self.client.get(operator_setup.PAGE,headers={'Accept-Language':'zh-CN'}).get_data(as_text=True)
        self.assertIn('和其他伺服器聊天',page);self.assertIn('id="f-off" value="off" checked',page)
        self.assertEqual(self.post(headers={},mode='open').status_code,403)
        self.assertEqual(self.post(mode='sideways').status_code,400)
        self.assertEqual(self.post(mode='allowlist',servers='x\n'*101).status_code,400)
        self.assertFalse((self.folder/'request.json').exists())
        response=self.post(mode='allowlist',servers='partner.example\n other.example ',blocked='spam.example')
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.json.loads((self.folder/'request.json').read_text()),
                         {'mode':'allowlist','servers':['partner.example','other.example'],'blocked':['spam.example']})
        self.assertIn('Applying',self.client.get(operator_setup.PAGE).get_data(as_text=True))
        self.post(mode='off',servers='a.example',blocked='b.example')
        self.assertEqual(self.json.loads((self.folder/'request.json').read_text()),{'mode':'off','servers':[],'blocked':[]})

    def test_private_network_is_explained(self):
        self.status(mode='allowlist',servers=['friend.example'])
        self.assertNotIn('This server is in a private network',self.client.get(operator_setup.PAGE).get_data(as_text=True))
        self.status(mode='allowlist',servers=['friend.example'],private_network=True)
        page=self.client.get(operator_setup.PAGE).get_data(as_text=True)
        self.assertIn('This server is in a private network',page);self.assertIn('&quot;Chosen servers&quot;',page)
        page=self.client.get(operator_setup.PAGE,headers={'Accept-Language':'zh-TW'}).get_data(as_text=True)
        self.assertIn('私有網路',page)

    def test_applied_state_and_refusal_are_shown(self):
        self.status(mode='allowlist',servers=['partner.example'],blocked=['spam.example'])
        page=self.client.get(operator_setup.PAGE).get_data(as_text=True)
        self.assertIn('id="f-allowlist" value="allowlist" checked',page);self.assertIn('Chosen servers · partner.example',page)
        self.assertIn('>spam.example</textarea>',page)
        # A home computer that sleeps cannot be reached; the card says so.
        self.assertIn('only while it is on',page)
        self.status(mode='off',error='A server cannot be its own name <b>')
        page=self.client.get(operator_setup.PAGE).get_data(as_text=True)
        self.assertIn('The last change was not applied: A server cannot be its own name &lt;b&gt;',page)
        for header,expected in (('zh-TW','和其他伺服器聊天'),('ja','ほかのサーバー'),('ko','다른 서버와 채팅')):
            self.assertIn(expected,self.client.get(operator_setup.PAGE,headers={'Accept-Language':header}).get_data(as_text=True))


from guduu_personal.accounts import server_setup


class AppServerSetup(unittest.TestCase):
    """Server setup from the App: a setup code printed on the server makes an account the administrator."""
    def setUp(self):
        import tempfile, json as _json
        self.json=_json
        (service.ROOT/operator_setup.FILE).unlink(missing_ok=True)
        node_provider.path(service.ROOT).unlink(missing_ok=True); node_provider._cache.clear()
        self.addCleanup(lambda:((service.ROOT/operator_setup.FILE).unlink(missing_ok=True),
                                node_provider.path(service.ROOT).unlink(missing_ok=True),node_provider._cache.clear()))
        self.folder=__import__('pathlib').Path(tempfile.mkdtemp())
        patcher=patch.dict(os.environ,{'PERSONAL_FEDERATION_DIR':str(self.folder)});patcher.start();self.addCleanup(patcher.stop)
        self.actor='one'
        who=patch.object(service,'identify',side_effect=lambda:self.actor);who.start();self.addCleanup(who.stop)
        self.app=Flask('server-setup-test');self.app.register_blueprint(server_setup.blueprint(service))
        self.client=self.app.test_client()

    def get(self,**headers):
        return self.client.get(server_setup.PATH,headers=headers)

    def post(self,headers=None,**body):
        return self.client.post(server_setup.PATH,json=body,headers=headers or {})

    def test_nobody_is_administrator_until_a_code_is_entered(self):
        self.assertEqual(self.get().get_json(),{'administrator':False,'claimed':False})
        self.assertEqual(self.post(action='provider',endpoint='https://api.openai.com/v1',model='m',key='k').status_code,403)
        self.assertIsNone(node_provider.load(service))
        code=server_setup.create_code(service.ROOT)
        self.assertRegex(code,r'^[A-Z2-9]{5}-[A-Z2-9]{5}$')
        state=self.post(action='claim',code=code.lower().replace('-',' ')).get_json()
        self.assertTrue(state['administrator']);self.assertFalse(state['provider']['configured'])
        self.assertEqual([p['id'] for p in state['presets']],['openai','ollama'])
        # Single use: a second account cannot reuse it.
        self.actor='two'
        self.assertEqual(self.post(action='claim',code=code).status_code,403)
        self.assertEqual(self.get().get_json(),{'administrator':False,'claimed':True})

    def test_only_the_administrator_changes_the_provider_and_never_sees_the_key(self):
        self.post(action='claim',code=server_setup.create_code(service.ROOT))
        response=self.post(action='provider',endpoint='https://api.openai.com/v1',model='gpt-test',key='operator-secret')
        self.assertEqual(response.status_code,200)
        self.assertNotIn('operator-secret',response.get_data(as_text=True))
        self.assertEqual(response.get_json()['provider'],{'configured':True,'endpoint':'https://api.openai.com/v1','model':'gpt-test','key':True})
        self.assertEqual(node_provider.load(service)['key'],'operator-secret')
        self.assertEqual(self.post(action='provider',endpoint='http://example.com/v1',model='m').get_json(),{'error':'HTTPS_REQUIRED'})
        # An empty key keeps the stored key for the same address.
        self.post(action='provider',endpoint='https://api.openai.com/v1',model='other')
        self.assertEqual(node_provider.load(service)['key'],'operator-secret')
        self.actor='two'
        self.assertEqual(self.post(action='provider',endpoint='https://api.openai.com/v1',model='x',key='y').get_json(),{'error':'NOT_ADMINISTRATOR'})
        self.assertEqual(node_provider.load(service)['model'],'other')

    def test_a_new_code_hands_the_server_to_another_account(self):
        self.post(action='claim',code=server_setup.create_code(service.ROOT))
        self.actor='two'
        self.assertTrue(self.post(action='claim',code=server_setup.create_code(service.ROOT)).get_json()['administrator'])
        self.actor='one'
        self.assertFalse(self.get().get_json()['administrator'])

    def test_wrong_codes_use_up_the_code_and_expired_codes_fail(self):
        code=server_setup.create_code(service.ROOT)
        for _ in range(server_setup.TRIES):
            self.assertEqual(self.post(action='claim',code='AAAAA-AAAAA').status_code,403)
        self.assertEqual(self.post(action='claim',code=code).status_code,403)
        code=server_setup.create_code(service.ROOT)
        with patch.object(server_setup.time,'time',return_value=__import__('time').time()+server_setup.CODE_SECONDS+1):
            self.assertEqual(self.post(action='claim',code=code).status_code,403)
        self.assertEqual(self.post(action='claim',code=code).status_code,403)
        self.assertFalse(self.get().get_json()['claimed'])

    def test_other_sites_are_refused(self):
        self.assertEqual(self.get(Origin='https://evil.example').status_code,403)
        code=server_setup.create_code(service.ROOT)
        self.assertEqual(self.post(headers={'Origin':'https://evil.example'},action='claim',code=code).status_code,403)
        self.assertEqual(self.post(headers={'Origin':service.ORIGIN},action='claim',code=code).status_code,200)

    def test_federation_request_from_the_app(self):
        self.post(action='claim',code=server_setup.create_code(service.ROOT))
        self.assertIsNone(self.get().get_json()['federation'])
        self.assertEqual(self.post(action='federation',mode='open').status_code,409)
        (self.folder/'status.json').write_text(self.json.dumps({'version':1,'available':True,'mode':'off','servers':[],'blocked':[]}))
        self.assertEqual(self.post(action='federation',mode='allowlist',servers='a.example').status_code,400)
        state=self.post(action='federation',mode='allowlist',servers=['a.example','b.example']).get_json()
        self.assertTrue(state['federation']['pending'])
        self.assertEqual(self.json.loads((self.folder/'request.json').read_text()),
                         {'mode':'allowlist','servers':['a.example','b.example'],'blocked':[]})
        self.actor='two'
        self.assertEqual(self.post(action='federation',mode='off').status_code,403)

    def test_managed_node_has_no_server_setup(self):
        with service.app.test_client() as client:
            self.assertEqual(client.get(server_setup.PATH).status_code,404)
        with self.assertRaises(RuntimeError):service.setup_code()
