#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run the fixed P0 acceptance suite against disposable data and denied sockets.

This is automated fixture acceptance, never physical/device/provider acceptance.
For OS-level isolation run this command in a container with --network none.
"""
from personal_test_layout import fixtures, fixture_import_paths
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SUITE = (
    'test_prompt_amplifier', 'test_prompt_amplifier_media', 'test_prompt_amplifier_api', 'test_prompt_amplifier_route',
    'test_tool_protocol', 'test_execution_replay', 'test_p0_context_budget', 'test_p0_context_replay', 'test_p0_execution_trace', 
    'test_privacy_av_transport', 'test_privacy_av', 'test_complex_office', 'test_privacy_office', 'test_privacy_media_transport', 'test_privacy_media_review', 'test_privacy_media', 'test_privacy_pairing', 'test_privacy_tasks', 'test_privacy_boundary', 'test_privacy_http', 'test_sessions', 'test_main_ai_p0', 'test_agent_loop', 'test_capability_catalog',
    'test_connection_tasks', 'test_gmail_connection', 'test_gmail_outbox',
    'test_gmail_attachments', 'test_gmail_recovery_intent', 'test_connector_recovery',
    'test_goal_execution', 'test_goal_execution_integration', 'test_goal_followup',
    'test_goal_worker_runtime', 'test_goal_worker_health', 'test_goal_heartbeat',
    'test_terminal_prompt_budget', 'test_terminal_decision_schema',
)
FENCE = '''import socket
def deny(*args, **kwargs):
    raise RuntimeError('P0_ACCEPTANCE_NETWORK_DISABLED')
socket.socket.connect = deny
socket.socket.connect_ex = deny
socket.create_connection = deny
socket.getaddrinfo = deny
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    module=ROOT/'editions/global/personal'
    with tempfile.TemporaryDirectory(prefix='guduu-p0-acceptance-') as temp:
        sandbox=Path(temp);(sandbox/'sitecustomize.py').write_text(FENCE)
        paths=[sandbox,module,*fixture_import_paths(module),ROOT/'contracts',*sorted((ROOT/'packages').iterdir())]
        env={'PATH':os.defpath,'PERSONAL_NODE_MODE':'managed','HOME':temp,'TMPDIR':temp,'PYTHONPATH':os.pathsep.join(map(str,paths)),
             'PYTHONDONTWRITEBYTECODE':'1','PYTEST_DISABLE_PLUGIN_AUTOLOAD':'1'}
        xml=sandbox/'results.xml'
        code="""import socket,pytest
try: socket.create_connection(('fixture.invalid',443))
except RuntimeError as exc: assert str(exc)=='P0_ACCEPTANCE_NETWORK_DISABLED'
else: raise AssertionError('network fence missing')
raise SystemExit(pytest.main(__import__('sys').argv[1:]))
"""
        result=subprocess.run([sys.executable,'-c',code,'-q','--junitxml='+str(xml),
                               *[str(fixtures(module)[name]) for name in SUITE]],cwd=ROOT,env=env,
                              capture_output=True,text=True,timeout=120)
        counts={}
        if xml.exists():
            for suite in ET.parse(xml).getroot().iter('testsuite'):
                for key in ('tests','failures','errors','skipped'):
                    counts[key]=counts.get(key,0)+int(suite.get(key,'0'))
        passed=result.returncode==0 and counts.get('tests',0)>0 and not counts.get('failures') and not counts.get('errors')
        report={'status':'passed' if passed else 'failed','counts':counts,'suite':list(SUITE),
                'isolation':{'disposable_data':True,'inherited_credentials':False,'python_socket_calls':'denied'},
                'source_hashes':{str(p.relative_to(module)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted([*module.glob('*.py'), *(module/'guduu_personal').rglob('*.py')])},
                'physical_acceptance':False,'live_provider_acceptance':False}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2)+'\n')
        args.report.with_suffix('.log').write_text(result.stdout+result.stderr)
        print(result.stdout+result.stderr)
        return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
