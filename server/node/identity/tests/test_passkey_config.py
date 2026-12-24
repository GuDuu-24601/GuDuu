# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import pytest
from guduu_node_identity.serve import passkey_web_config, SettingsError

def test_web_only_sidecar_preserves_shared_config(tmp_path):
    path = tmp_path / 'identity.json'
    config = {'issuer': 'https://node.example'}
    path.write_text(json.dumps(config))
    original = path.read_bytes()
    assert passkey_web_config(config, str(path)) is config
    sidecar = tmp_path / 'identity.json.passkeys'
    sidecar.write_text(json.dumps({'origin': 'https://node.example'}))
    sidecar.chmod(0o600)
    assert passkey_web_config(config, str(path))['passkey_origin'] == 'https://node.example'
    assert path.read_bytes() == original and 'passkey_origin' not in config

@pytest.mark.parametrize('value', [{'origin':'http://node.example'}, {'origin':'https://node.example/path'}, {'origin':'https://node.example','unknown':True}, {'origin':None}])
def test_reject_invalid_sidecar(tmp_path, value):
    path = tmp_path / 'identity.json'
    sidecar = tmp_path / 'identity.json.passkeys'
    sidecar.write_text(json.dumps(value)); sidecar.chmod(0o600)
    with pytest.raises(SettingsError):passkey_web_config({}, str(path))
