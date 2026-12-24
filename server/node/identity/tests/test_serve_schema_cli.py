# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Combined schema installation must finish every requested stage."""
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, inspect

from guduu_node_identity import serve, server_access, federation_store


@pytest.fixture
def installer(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'schemas.db'))
    monkeypatch.setenv(serve.CONFIG_ENV, str(tmp_path / 'config.json'))
    monkeypatch.setattr(serve, 'load_config', lambda _: {
        'web_client_url': 'http://localhost:8810',
    })
    monkeypatch.setattr(serve, 'engine_from_config', lambda _: engine)
    return engine


def test_combined_server_admission_installs_federation(installer):
    assert serve.main(['--install-schema', '--install-federation-schema',
                       '--install-trust-schema', '--install-revocation-schema',
                       '--install-server-access-schema']) == 0
    tables = set(inspect(installer).get_table_names())
    assert set(server_access.metadata.tables) <= tables
    assert set(federation_store.metadata.tables) <= tables


def test_standalone_server_admission_only_installs_its_own_tables(installer):
    assert serve.main(['--install-server-access-schema']) == 0
    assert set(inspect(installer).get_table_names()) == set(server_access.metadata.tables)


def test_server_admission_failure_propagates_and_disposes_engine(installer, monkeypatch):
    failure = Mock(side_effect=RuntimeError('Synthetic schema failure'))
    federation = Mock()
    dispose = Mock(wraps=installer.dispose)
    monkeypatch.setattr(server_access, 'install_schema', failure)
    monkeypatch.setattr(federation_store, 'install_schema', federation)
    monkeypatch.setattr(installer, 'dispose', dispose)
    with pytest.raises(RuntimeError, match='Synthetic schema failure'):
        serve.main(['--install-server-access-schema', '--install-federation-schema'])
    federation.assert_not_called()
    dispose.assert_called_once()
