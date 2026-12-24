# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Worker client authorization is scoped, bounded, memory-only and renewable."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from guduu_node_identity.settings import SettingsError
from guduu_node_identity.revocation_worker import Transport, validate_worker_config


class WorkerTransportTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'worker.secret'
        self.path.write_text('test-only-'*8);os.chmod(self.path,0o600)
        self.options={'mas_origin':'http://localhost:8080','client_id':'01JB0000000000000000000WEB','client_secret_path':str(self.path)}

    def test_private_fixed_configuration_required(self):
        self.assertEqual(validate_worker_config(self.options),self.options)
        for changed in ({'mas_origin':'http://remote.example'}, {'client_id':'invalid'}, {'unexpected':True}):
            with self.assertRaises((ValueError, SettingsError)):validate_worker_config({**self.options,**changed})
        os.chmod(self.path,0o644)
        with self.assertRaises((ValueError, SettingsError)):validate_worker_config(self.options)

    def test_client_token_is_cached_and_renewed_before_expiry(self):
        connection=Mock();response=connection.getresponse.return_value;response.status=200
        response.read.side_effect=[json.dumps({'access_token':'test-only-a','token_type':'Bearer','scope':'urn:mas:admin','expires_in':60}).encode(),
                                   json.dumps({'access_token':'test-only-b','token_type':'Bearer','scope':'urn:mas:admin','expires_in':60}).encode()]
        transport=Transport(self.options['mas_origin'],client_id=self.options['client_id'],client_secret_path=str(self.path))
        with patch('guduu_node_identity.revocation_worker.http.client.HTTPConnection',return_value=connection), \
             patch('guduu_node_identity.revocation_worker.time.monotonic',side_effect=[100,110,131,131]):
            self.assertEqual(transport.access_token(),'test-only-a')
            self.assertEqual(transport.access_token(),'test-only-a')
            self.assertEqual(transport.access_token(),'test-only-b')
        self.assertEqual(connection.request.call_count,2)
        for call in connection.request.call_args_list:
            self.assertEqual(call.args[:2],('POST','/oauth2/token'))
            self.assertIn('scope=urn%3Amas%3Aadmin',call.args[2])
        self.assertEqual(len(list(Path(self.directory.name).iterdir())),1)

    def test_redirect_and_missing_scope_are_not_accepted(self):
        connection=Mock();response=connection.getresponse.return_value
        for status,body in [(302,{}),(200,{'access_token':'test-only','token_type':'Bearer','expires_in':60,'scope':'openid'})]:
            response.status=status;response.read.return_value=json.dumps(body).encode()
            transport=Transport(self.options['mas_origin'],client_id=self.options['client_id'],client_secret_path=str(self.path))
            with patch('guduu_node_identity.revocation_worker.http.client.HTTPConnection',return_value=connection):
                with self.assertRaises(ValueError):transport.access_token()
            self.assertIsNone(transport.cached_token)
