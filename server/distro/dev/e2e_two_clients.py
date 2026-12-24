#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Two-account Matrix delivery check for the loopback-only development stack.

Optionally reuse a browser test account with --first-email, otherwise create both.
Never print access tokens. Test accounts/messages remain available for UI review.
"""
import argparse
import base64
import hashlib
import http.cookiejar
import secrets
import time
import urllib.parse
import urllib.request

import e2e_login as api


class RenewableAuth(dict):
    """In-memory credentials for long loopback integration tests only."""
    def __init__(self, tokens, endpoint):
        super().__init__(Authorization='Bearer ' + tokens['access_token'])
        self.endpoint = endpoint
        self.user = None
        self.update_tokens(tokens)

    def update_tokens(self, tokens):
        self['Authorization'] = 'Bearer ' + tokens['access_token']
        self.refresh = tokens.get('refresh_token', getattr(self, 'refresh', None))
        self.renew_at = time.monotonic() + max(0, int(tokens.get('expires_in', 300)) - 30)

    def renew_if_needed(self):
        if time.monotonic() < self.renew_at:
            return
        if not self.refresh:
            raise RuntimeError('Long integration test requires renewable credentials')
        response = api.request('POST', self.endpoint, data={
            'grant_type': 'refresh_token', 'refresh_token': self.refresh, 'client_id': api.CLIENT_ID})
        if response.status != 200:
            raise RuntimeError(f'Test credential renewal failed: HTTP {response.status}')
        tokens = response.json()
        who = api.request('GET', api.SYNAPSE + '/_matrix/client/v3/account/whoami',
                          headers={'Authorization': 'Bearer ' + tokens['access_token']})
        if who.status != 200 or who.json().get('user_id') != self.user:
            raise RuntimeError('Test credential renewal changed identity')
        self.update_tokens(tokens)


def login(email, *, renewable=False):
    api.EMAIL = email
    api._cookies = http.cookiejar.CookieJar()
    api._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(api._cookies), api._NoRedirect())
    meta = api.auth_metadata()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = dict(response_type="code", client_id=api.CLIENT_ID, redirect_uri=api.REDIRECT_URI,
                  scope=f"urn:matrix:org.matrix.msc2967.client:api:* urn:matrix:org.matrix.msc2967.client:device:E2E{secrets.token_hex(4)}",
                  state=secrets.token_hex(16), code_challenge=challenge, code_challenge_method="S256")
    code = api.browser_login(meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(params))
    response = api.request("POST", meta["token_endpoint"], data=dict(grant_type="authorization_code", code=code,
                           redirect_uri=api.REDIRECT_URI, client_id=api.CLIENT_ID, code_verifier=verifier))
    if response.status != 200:
        raise SystemExit(f"Token exchange failed: HTTP {response.status}")
    auth = RenewableAuth(response.json(), meta["token_endpoint"]) if renewable else {"Authorization": "Bearer " + response.json()["access_token"]}
    user = call("GET", "/account/whoami", auth)["user_id"]
    if renewable:
        auth.user = user
    return auth, user


def call(method, path, auth, body=None):
    response = api.request(method, api.SYNAPSE + "/_matrix/client/v3" + path, headers=auth, json_body=body)
    if response.status != 200:
        raise SystemExit(f"Matrix action failed: {method} HTTP {response.status}")
    return response.json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-email")
    args = parser.parse_args()
    if args.first_email and not args.first_email.endswith("@example.com"):
        parser.error("Only example.com development accounts may be reused")
    api.wait_ready()
    a, _ = login(args.first_email or f"e2e-a-{secrets.token_hex(4)}@example.com")
    b, peer = login(f"e2e-b-{secrets.token_hex(4)}@example.com")
    rooms = call("GET", "/joined_rooms", a)["joined_rooms"]
    room = rooms[0] if args.first_email and rooms else call("POST", "/createRoom", a, {"name": "Matrix two-client check", "preset": "private_chat"})["room_id"]
    path = "/rooms/" + urllib.parse.quote(room, safe="")
    call("POST", path + "/invite", a, {"user_id": peer})
    call("POST", "/join/" + urllib.parse.quote(room, safe=""), b, {})
    run_id = secrets.token_hex(3)
    for sender, receiver, text in [(a, b, "GuDuu integration: account A to account B"), (b, a, "GuDuu integration: account B to account A")]:
        text += f" [{run_id}]"
        txn = secrets.token_hex(12)
        endpoint = path + "/send/m.room.message/" + txn
        event = call("PUT", endpoint, sender, {"msgtype": "m.text", "body": text})["event_id"]
        repeated = call("PUT", endpoint, sender, {"msgtype": "m.text", "body": text})["event_id"]
        assert repeated == event, "Transaction retry created another event"
        received = call("GET", path + "/event/" + urllib.parse.quote(event, safe=""), receiver)
        assert received["content"]["body"] == text
    print("PASS: two GuDuu identities, private invite/join, bidirectional delivery and idempotent transaction retry")


if __name__ == "__main__":
    main()
