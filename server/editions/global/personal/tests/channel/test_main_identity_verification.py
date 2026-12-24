# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""No-network regressions for saved-credential publication."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import main_identity_provisioner as p

class VerificationTests(unittest.TestCase):
    def test_internal_verifier_passes_secret_only_on_stdin(self):
        cfg={'matrix_url':'http://synapse:8008','matrix_python_command':['docker','exec','-i','identity','python']}
        with patch.object(p,'command',return_value='{"verified":true}') as cmd:
            p.verify_credential(cfg,'@robot:node','test-secret')
        self.assertNotIn('test-secret',str(cmd.call_args.args))
        code=cmd.call_args.kwargs['stdin']
        compile(code,'verifier','exec')
        self.assertIn('NoRedirect()',code)
        self.assertIn('ProxyHandler({})',code)
        self.assertIn('test-secret',code)

    def test_wrong_identity_or_invalid_response_rejected(self):
        for reply in ['{"verified":false}','{}','not json']:
            with self.subTest(reply=reply), patch.object(p,'command',return_value=reply):
                with self.assertRaises((p.Uncertain,ValueError)):
                    p.verify_credential({'matrix_url':'http://synapse:8008','matrix_python_command':['python']},'robot','token')

    def test_resume_saved_credential_never_reissues(self):
        for valid in (True,False):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);(root/'journal').mkdir();server='node';owner='@guduu1'+'a'*38+':node';address='guduu1'+'b'*38;key=b'x'*32
                token=p.queue.identifier(key,server,owner);request=root/(token+'.request.json')
                p.queue.atomic(request,p.queue.encode(key,dict(version=1,namespace=p.queue.NAMESPACE,server=server,owner=owner,id=token)))
                journal=root/'journal'/(token+'.json');p.queue.atomic(journal,dict(stage='credential_saved',address=address,access_token='saved-token'))
                registry=root/'registry.json';p.queue.atomic(registry,dict(version=1,identities=[]))
                cfg=dict(server=server,state_directory=str(root/'journal'),registry=str(registry),identity_python_command=['identity'])
                with patch.object(p,'command',return_value='{"active":true}') as cmd, patch.object(p,'verify_credential',side_effect=None if valid else p.Uncertain()) as verify:
                    p.run_one(cfg,key,request)
                verify.assert_called_once_with(cfg,'@'+address+':node','saved-token')
                self.assertTrue(all(c.args[0]==['identity'] for c in cmd.call_args_list))
                self.assertEqual(len(json.loads(registry.read_text())['identities']),int(valid))
                self.assertEqual(json.loads(journal.read_text())['stage'],'ready' if valid else 'credential_saved')
                self.assertEqual(p.queue.decode(key,root/(token+'.status.json'))['state'],'ready' if valid else 'needs_review')

def registered_request(root):
    """A request whose account MAS has registered but which has no token yet."""
    (root/'journal').mkdir();server='node';owner='@guduu1'+'a'*38+':node';address='guduu1'+'b'*38;key=b'x'*32
    token=p.queue.identifier(key,server,owner);request=root/(token+'.request.json')
    p.queue.atomic(request,p.queue.encode(key,dict(version=1,namespace=p.queue.NAMESPACE,server=server,owner=owner,id=token)))
    journal=root/'journal'/(token+'.json');p.queue.atomic(journal,dict(stage='registered',address=address))
    registry=root/'registry.json';p.queue.atomic(registry,dict(version=1,identities=[]))
    cfg=dict(server=server,state_directory=str(root/'journal'),registry=str(registry),identity_python_command=['identity'],mas_command=['mas'])
    return cfg,key,request,journal,registry,address,root/(token+'.status.json')


class HomeserverReady(unittest.TestCase):
    def test_token_is_issued_only_after_the_homeserver_has_the_account(self):
        calls=[]
        def command(prefix,arguments=(),stdin=None):
            calls.append(('mas',tuple(arguments)) if prefix==['mas'] else ('identity',))
            return 'Compatibility token issued: '+'t'*40+'\n' if prefix==['mas'] else '{"active":true}'
        def has(cfg,robot):
            calls.append(('profile',robot));return sum(c[0]=='profile' for c in calls)>2
        with tempfile.TemporaryDirectory() as tmp:
            cfg,key,request,journal,registry,address,status=registered_request(Path(tmp))
            with patch.object(p,'command',side_effect=command),patch.object(p,'homeserver_has',side_effect=has),\
                    patch.object(p,'verify_credential'),patch.object(p.time,'sleep'):
                p.run_one(cfg,key,request)
            issue=calls.index(('mas',('manage','issue-compatibility-token',address)))
            self.assertEqual([c for c in calls[:issue] if c[0]=='profile'],[('profile','@'+address+':node')]*3)
            self.assertEqual(json.loads(journal.read_text())['stage'],'ready')
            self.assertEqual(p.queue.decode(key,status)['state'],'ready')
            self.assertEqual(len(json.loads(registry.read_text())['identities']),1)

    def test_slow_homeserver_leaves_the_request_pending_without_issuing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg,key,request,journal,registry,address,status=registered_request(Path(tmp))
            with patch.object(p,'command',return_value='{"active":true}') as cmd,\
                    patch.object(p,'homeserver_has',return_value=False) as has,patch.object(p.time,'sleep') as sleep:
                p.run_one(cfg,key,request)
            self.assertEqual(has.call_count,8);self.assertEqual(sleep.call_count,7)
            self.assertFalse(any(c.args[0]==['mas'] for c in cmd.call_args_list))
            self.assertEqual(json.loads(journal.read_text())['stage'],'registered')
            self.assertFalse(status.exists())

    def test_profile_check_is_an_unauthenticated_read(self):
        cfg={'matrix_url':'http://synapse:8008','matrix_python_command':['docker','exec','-i','identity','python']}
        for reply,expected in (('{"status":200}',True),('{"status":404}',False)):
            with self.subTest(reply=reply),patch.object(p,'command',return_value=reply) as cmd:
                self.assertIs(p.homeserver_has(cfg,'@robot:node'),expected)
            code=cmd.call_args.kwargs['stdin'];compile(code,'profile','exec')
            self.assertIn("'http://synapse:8008/_matrix/client/v3/profile/@robot:node'",code)
            self.assertNotIn('Authorization',code);self.assertIn('NoRedirect()',code);self.assertIn('ProxyHandler({})',code)
        for reply in ('{"status":500}','{"status":302}','{}','not json'):
            with self.subTest(reply=reply),patch.object(p,'command',return_value=reply):
                with self.assertRaises((p.Uncertain,ValueError)):p.homeserver_has(cfg,'@robot:node')


class OperatorCopy(unittest.TestCase):
    def test_runs_from_the_operator_directory_without_the_personal_package(self):
        import shutil,subprocess,sys
        personal=Path(p.__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            # The same two files distro/business-node/bundle.py ships to the node.
            shutil.copy(personal/'main_identity_provisioner.py',tmp)
            shutil.copy(personal/'guduu_personal/channel/main_identity_queue.py',tmp)
            code=("import sys;sys.path.insert(0,sys.argv[1]);import main_identity_provisioner as m;"
                  "print(m.queue.__name__,m.privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY'))")
            out=subprocess.run([sys.executable,'-I','-c',code,tmp],capture_output=True,text=True,cwd=tmp,env={})
            self.assertEqual(out.returncode,0,out.stderr[-800:])
            self.assertEqual(out.stdout.split(),['main_identity_queue','0'])


class PublicBindings(unittest.TestCase):
    def test_lists_owners_for_the_homeserver_without_credentials(self):
        server='node';owner='@guduu1'+'a'*38+':node';robot='@guduu1'+'b'*38+':node'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);registry=root/'registry.json';target=root/'owners.json'
            p.queue.atomic(registry,dict(version=1,identities=[dict(owner=owner,user_id=robot,kind='personal-main-ai',access_token='saved-token')]))
            p.publish_bindings(dict(server=server,registry=str(registry)))
            self.assertFalse(target.exists())
            cfg=dict(server=server,registry=str(registry),public_bindings=str(target))
            p.publish_bindings(cfg)
            self.assertEqual(json.loads(target.read_text()),{'version':1,'owners':{robot:owner}})
            self.assertEqual(target.stat().st_mode&0o777,0o644)
            before=target.stat().st_ino;p.publish_bindings(cfg)
            self.assertEqual(target.stat().st_ino,before)
            target.unlink();target.symlink_to(registry)
            with self.assertRaises(ValueError):p.publish_bindings(cfg)

if __name__=='__main__':unittest.main()
