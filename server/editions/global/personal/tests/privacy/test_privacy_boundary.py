# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import ast
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from guduu_personal.privacy import privacy_boundary

class PrivacyBoundaryTests(unittest.TestCase):
    def test_legacy_default_is_explicitly_unprotected(self):
        with patch.dict(os.environ,{},clear=True):privacy_boundary.require_provider_admission()
    def test_required_and_invalid_configuration_fail_closed(self):
        for mode in ('1','true','','unknown'):
            with self.subTest(mode=mode),patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':mode}):
                with self.assertRaises(RuntimeError):privacy_boundary.require_provider_admission()
    def test_actual_ask_rejects_before_client_routing_or_meter(self):
        import asyncio
        import sys
        import types
        tree=ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='SingleCall')
        method=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='ask')
        namespace={};exec(compile(ast.Module(body=[method],type_ignores=[]),'runtime.py','exec'),namespace)
        stubs={name:types.ModuleType(name) for name in ('context_budget','execution_trace','task_budget')}
        with patch.dict(sys.modules,stubs),patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}):
            with self.assertRaisesRegex(RuntimeError,'LOCAL_PRIVACY_GATEWAY_UNAVAILABLE'):
                asyncio.run(namespace['ask'](object(),[]))

    def test_bodyless_http_helpers_apply_final_request_guard(self):
        from guduu_personal.privacy import privacy_http
        with patch.object(privacy_boundary, 'protect', side_effect=RuntimeError('blocked')) as guard:
            for method in ('head', 'options', 'delete'):
                with self.subTest(method=method), self.assertRaisesRegex(RuntimeError, 'blocked'):
                    getattr(privacy_http, method)('https://fixture.invalid', trust_env=False)
                self.assertEqual(guard.call_args.args[0].method, method.upper())

    def test_no_new_raw_network_imports(self):
        root=Path(__file__).resolve().parents[2]
        # Native SDK is guarded at construction; Gemini uses exact native review admission.
        exceptions={'gemini_cli_account.py','native_provider.py','media_broker_client.py','office_broker_client.py','page_render_client.py','privacy_boundary.py','privacy_http.py','main_identity_provisioner.py','replay_runner.py'}
        for path in [*root.glob('*.py'), *(root / 'guduu_personal').rglob('*.py')]:
            if path.name.startswith('test') or path.name in exceptions:continue
            for node in ast.walk(ast.parse(path.read_text())):
                names=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else []
                self.assertFalse(any(any(n==prefix or n.startswith(prefix+'.') for prefix in ('httpx','httpx2','requests','aiohttp','urllib.request','http.client','socket','openai','anthropic','websocket','websockets','pywebpush')) for n in names),path.name)

    def test_brokers_only_construct_local_unix_stream_sockets(self):
        from guduu_personal.search import page_render_client
        for name in ('office_broker_client.py','media_broker_client.py','page_render_client.py'):
            module=page_render_client if name=='page_render_client.py' else __import__('guduu_personal.domain_imports', fromlist=['__name__']).import_module(name[:-3])
            tree=ast.parse(Path(module.__file__).read_text())
            calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='socket']
            self.assertEqual(len(calls),1,name)
            self.assertEqual(ast.unparse(calls[0]),'socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)',name)
