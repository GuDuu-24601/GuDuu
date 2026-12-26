# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from guduu_node_identity import number_admin, number_pool, serve


def test_a_refused_rebind_prints_one_line_with_what_to_check(monkeypatch, capsys):
    monkeypatch.setenv('GUDUU_IDENTITY_CONFIG', 'unused')
    monkeypatch.setattr(serve, 'load_config', lambda path: {'server_name': 'home.example.com'})
    monkeypatch.setattr(serve, 'engine_from_config', lambda config: None)
    def refuse(*args, **kwargs):
        raise ValueError('ACCOUNT_NOT_FOUND')
    monkeypatch.setattr(number_pool, 'rebind', refuse)
    code = number_admin.main(['rebind', '--address', 'guduu1nobody', '--number', '58213', '--reason', 'check'])
    err = capsys.readouterr().err
    assert code == 1
    assert err == 'Refused: ACCOUNT_NOT_FOUND (no account has that --address on this server)\n'
