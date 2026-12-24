# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""運行入口：配置字段校驗、數據庫地址校驗、從文件裝配出可用的應用。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from guduu_node_identity import SettingsError, install_schema
from guduu_node_identity.serve import build_app, engine_from_config, load_config

from helpers import REDIRECT_URI, SIGNING_KEY, Mailbox


class ServeTests(unittest.TestCase):



    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)

        def secret(name: str, data: bytes) -> str:
            path = root / name
            path.write_bytes(data)
            os.chmod(path, 0o600)
            return str(path)

        self.config = {
            "issuer": "http://localhost:8090",
            "server_name": "localhost",
            "master_key_path": secret("master.key", os.urandom(32)),
            "master_key_version": 1,
            "signing_key_path": secret(
                "signing.pem",
                SIGNING_KEY.private_bytes(
                    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
                ),
            ),
            "client_id": "mas",
            "client_secret_path": secret("client.secret", b"c" * 64),
            "redirect_uris": [REDIRECT_URI],
            "database_url_path": secret("db.url", b"postgresql+psycopg://u:p@db:5432/identity"),
        }
        self.config_path = root / "identity.json"
        self.config_path.write_text(json.dumps(self.config))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_finance_and_reviewed_operator_routes_mount_after_app_creation(self):
        from guduu_identity.address import encode_address
        from guduu_node_identity import trust_management, federation_store, finance_directory, node_admin_control
        engine = create_engine('sqlite+pysqlite://', poolclass=StaticPool)
        try:
            install_schema(engine)
            trust_management.install_schema(engine)
            federation_store.install_schema(engine)
            finance_directory.metadata.create_all(engine)
            node_admin_control.install(engine)
            config = dict(self.config, trust_operators=[encode_address(bytes([71]) * 20)],
                          finance_admin_config_path=str(Path(self.tmp.name) / 'finance.json'),
                          node_admin_config_path=str(Path(self.tmp.name) / 'operator.json'))
            app = build_app(config, message_delivery=Mailbox(), engine=engine)
            for route in (finance_directory.PATH, node_admin_control.PATH):
                self.assertEqual(app.test_client().post(route, json={}).status_code, 403)
        finally:
            engine.dispose()

    def test_finance_sidecar_keeps_shared_worker_config_unchanged(self):
        from guduu_node_identity.serve import finance_web_config
        original = self.config_path.read_bytes()
        sidecar = Path(str(self.config_path) + '.finance')
        values = dict(finance_admin_config_path='/state/finance.json', node_admin_config_path='/state/operator.json')
        sidecar.write_text(json.dumps(values)); sidecar.chmod(0o600)
        shared = load_config(str(self.config_path))
        self.assertNotIn('finance_admin_config_path', shared)
        self.assertEqual(finance_web_config(shared, str(self.config_path)), dict(shared, **values))
        self.assertEqual(self.config_path.read_bytes(), original)
        sidecar.chmod(0o644)
        from guduu_editions.files import OperatorFileError
        with self.assertRaises(OperatorFileError):
            finance_web_config(shared, str(self.config_path))

    def test_load_config_validates_fields(self) -> None:
        self.assertEqual(load_config(str(self.config_path))["client_id"], "mas")
        for mutate in (
            lambda c: c.pop("issuer"),
            lambda c: c.update(unexpected=1),
            lambda c: c.update(redirect_uris="https://x"),
        ):
            config = dict(self.config)
            mutate(config)
            self.config_path.write_text(json.dumps(config))
            with self.assertRaises(SettingsError):
                load_config(str(self.config_path))




    def test_database_url_must_be_postgres_psycopg(self) -> None:
        Path(self.config["database_url_path"]).write_bytes(b"sqlite:///tmp/x.db")
        with self.assertRaises(SettingsError):
            engine_from_config(self.config)





    def test_build_app_from_files(self) -> None:
        engine = create_engine("sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        install_schema(engine)
        app = build_app(self.config, message_delivery=Mailbox(), engine=engine)
        client = app.test_client()
        doc = client.get("/.well-known/openid-configuration", base_url="http://localhost:8090").get_json()
        self.assertEqual(doc["issuer"], "http://localhost:8090")

    def test_federation_config_is_loaded_by_real_assembly(self):
        from guduu_node_identity.federation_store import install_schema as install_federation
        root = Path(self.tmp.name)
        public = root / 'peer-public.pem'
        public.write_bytes(SIGNING_KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        public.chmod(0o600)
        federation = root / 'federation.json'
        federation.write_text(json.dumps({'providers':[{
            'id':'peer', 'name':'Trusted peer', 'issuer':'https://peer.example',
            'client_id':'local-at-peer', 'client_secret_path':self.config['client_secret_path'],
            'public_key_path':str(public), 'allow_registration':True,
        }], 'clients':[]}))
        federation.chmod(0o600)
        config = dict(self.config, federation_config_path=str(federation))
        self.config_path.write_text(json.dumps(config))
        config = load_config(str(self.config_path))
        engine = create_engine('sqlite://')
        try:
            install_schema(engine)
            install_federation(engine)
            app = build_app(config, message_delivery=Mailbox(), engine=engine)
            response = app.test_client().get('/login', base_url=config['issuer'])
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('/federation/start/peer', response.get_data(as_text=True))
            self.assertIn('/federation/start/<provider_id>', {str(rule) for rule in app.url_map.iter_rules()})
        finally:
            engine.dispose()




if __name__ == "__main__":
    unittest.main()

    def test_revocation_requires_worker_configuration_before_enabling(self):
        engine = create_engine('sqlite+pysqlite://', poolclass=StaticPool)
        install_schema(engine)
        with self.assertRaises(SettingsError):
            build_app({**self.config, 'session_revocation':True}, message_delivery=Mailbox(), engine=engine)







