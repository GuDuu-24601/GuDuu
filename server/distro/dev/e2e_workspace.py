#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Check people search, an invitation and the Main AI controls between two new accounts.

Local development only. Start the stack first. No model is called.
"""
import secrets

import e2e_login as api
from e2e_two_clients import call, login

ORIGIN = 'https://localhost'
BASE = 'http://localhost:8090/organizations/api/v1/'


def org(method, path, auth, body=None, *, status=200, origin=ORIGIN):
    response = api.request(method, BASE + path, headers={**auth, 'Origin': origin}, json_body=body)
    assert response.status == status, f'{method} {path}: HTTP {response.status} {response.text[:300]}'
    return response.json()


def main():
    api.wait_ready()
    a, owner = login(f'e2e-a-{secrets.token_hex(4)}@example.com')
    b, guest = login(f'e2e-b-{secrets.token_hex(4)}@example.com')

    org('GET', 'people/profile', {}, status=401)
    org('GET', 'people/profile', a, origin='https://evil.example', status=403)
    number = org('GET', 'people/profile', b)['number']
    found = org('POST', 'people/search', a, {'query': number})['people']
    assert [p['number'] for p in found] == [number], 'The second account was not found by its number'

    room = call('POST', '/createRoom', a, {'name': 'Workspace check', 'preset': 'private_chat', 'room_version': '11',
        'creation_content': {'type': 'm.space', 'co.guduu.kind': 'organization'}})['room_id']
    seen = org('GET', 'workspace?room_id=' + room, a)
    org('GET', 'workspace?room_id=' + room, b, status=403)
    org('POST', 'workspace', a, {'room_id': room, 'fingerprint': seen['fingerprint'], 'consent': True})
    made = org('POST', 'workspace/invite-codes', a, {'room_id': room, 'action': 'create', 'seconds': 3600, 'capacity': 1, 'consent': True})
    code = made['code']
    for action in ('preview', 'submit'):
        org('POST', 'workspace/join-applications', b, {'action': action, 'code': code, 'consent': True})
    waiting = org('GET', 'workspace/invite-codes?room_id=' + room, a)['applications']
    assert len(waiting) == 1 and guest.startswith('@' + waiting[0]['applicant']), 'The request to join is missing'

    for name in ('authority', 'supervisor', 'connectors'):
        path = 'workspace/main-ai-' + name + ('' if name == 'connectors' else '?scope=system')
        org('GET', path, a)
        org('GET', path, {}, status=401)
    print('PASS: people search, invitation request and Main AI controls')


if __name__ == '__main__':
    main()
