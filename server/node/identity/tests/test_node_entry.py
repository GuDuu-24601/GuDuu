# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from guduu_node_identity.node_entry import node_destination
from helpers import Harness

@pytest.mark.parametrize('value', ['http://evil.example', 'javascript:alert(1)', 'https://user:pass@evil.example', 'https://evil.example/?token=secret', 'https://evil.example/#token', 'https://evil.example/path', '//evil.example', 'https://evil.example\\@good.example', 'https://bad_host.example', 'https://evil.example:99999'])
def test_reject_unsafe_node_entries(value):
    with pytest.raises(ValueError):
        node_destination(value)


def test_public_destination_retains_mode_without_context():
    assert node_destination('team.example:8443/signup') == 'https://team.example:8443/login'
    assert node_destination('https://team.example', signup=True) == 'https://team.example/signup'


def test_login_and_signup_are_bound_to_deployed_server():
    h = Harness()
    for path in ['/login', '/signup']:
        html = h.get(path).get_data(as_text=True)
        assert 'node-address' not in html
        assert 'action="/nodes"' not in html
        assert 'action="/login"' in html
    assert h.post('/nodes', data={'csrf': h.csrf(), 'node_address': 'other.example'}).status_code == 404
