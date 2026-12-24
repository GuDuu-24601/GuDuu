# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Verified workspace association, without importing or granting membership.

A prepared association is NOT managed activation. Matrix remains authoritative for
collaboration until a reviewed controller can coordinate channel revocation.
Tokens are request-scoped; only configured upstream URLs are contacted.
"""
import hashlib
import json
import re
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

from sqlalchemy import select, insert
from sqlalchemy.exc import IntegrityError
from guduu_identity.address import is_account_address
from .service import OrgError
from .schema import workspace_link


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def upstream_error(exc, fallback="WORKSPACE_UNAVAILABLE", status=503):
    if exc.code == 401:
        return OrgError("LOGIN_REQUIRED", 401)
    if exc.code == 429:
        # Use only the bounded numeric delay; never expose an upstream error body.
        delay = 5
        try:
            raw = exc.read(16385)
            data = json.loads(raw) if len(raw) <= 16384 else {}
            milliseconds = data.get("retry_after_ms") if isinstance(data, dict) else None
            if type(milliseconds) is int and milliseconds >= 0:
                delay = max(1, min(120, (milliseconds + 999) // 1000))
        except (OSError, ValueError):
            pass
        return OrgError("WORKSPACE_RATE_LIMITED", 429, retry_after=delay)
    return OrgError(fallback, status)


def validate_upstream(url):
    if not isinstance(url, str):
        raise ValueError("Workspace upstream must be a URL")
    parts = urlsplit(url)
    if (parts.username or parts.password or parts.query or parts.fragment or parts.path not in {"", "/"}
            or not parts.hostname or not (parts.scheme == "https" or
                parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"})):
        raise ValueError("Workspace upstream requires an HTTPS origin (HTTP loopback only)")
    return url.rstrip("/")


class MatrixWorkspaceVerifier:
    def __init__(self, *, base_url, server_name, subject_kind, transport=None):
        self.base_url = validate_upstream(base_url)
        self.server_name = server_name
        self.subject_kind = subject_kind
        self.transport = transport or self._get

    def _get(self, path, token):
        # Only the homeserver's own authenticated module resources bypass the
        # client API prefix; they share the same origin and bearer.
        prefix = "" if path.startswith("/_synapse/client/") else "/_matrix/client/v3"
        req = Request(self.base_url + prefix + path,
                      headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
        try:
            # Neither proxies nor redirects may forward a user's bearer to another origin.
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise OrgError("WORKSPACE_UNAVAILABLE", 503)
                return json.loads(raw)
        except HTTPError as exc:
            # The optional native DM index is absent before a user has any DMs.
            # Only this read path may treat 404 as an empty account-data value.
            if exc.code == 404 and path.startswith('/user/') and path.endswith('/account_data/m.direct'):
                return {}
            if exc.code == 403:
                raise OrgError("FORBIDDEN", 403) from None
            raise upstream_error(exc) from None
        except (URLError, OSError, ValueError):
            raise OrgError("WORKSPACE_UNAVAILABLE", 503) from None

    def put_state(self, token, room, kind, content):
        req = Request(self.base_url + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/state/' + quote(kind, safe=''),
                      data=json.dumps(content).encode(), method='PUT',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                response.read(65536)
        except HTTPError as exc:
            raise upstream_error(exc, 'HANDOVER_PERMISSION', 409) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def _account_data_path(self, mxid, kind):
        if self.address(mxid) is None or not re.fullmatch(r"[a-z0-9_.]{1,64}", kind):
            raise OrgError("IDENTITY_UNAVAILABLE", 403)
        return (self.base_url + '/_matrix/client/v3/user/' + quote(mxid, safe='') +
                '/account_data/' + quote(kind, safe=''))

    def read_account_data(self, token, mxid, kind):
        """Read the token holder's own account data; absent data is None."""
        req = Request(self._account_data_path(mxid, kind),
                      headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise OrgError('WORKSPACE_UNAVAILABLE', 503)
                return json.loads(raw)
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise upstream_error(exc) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def write_account_data(self, token, mxid, kind, content):
        """Write the token holder's own account data. Synapse rejects any other user."""
        req = Request(self._account_data_path(mxid, kind), data=json.dumps(content).encode(), method='PUT',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                response.read(65536)
        except HTTPError as exc:
            raise upstream_error(exc, 'APPLICATION_CONSENT_FAILED', 409) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def invite_member(self, token, room, address):
        mxid = '@' + address + ':' + self.server_name
        if self.address(mxid) != address:
            raise OrgError('IDENTITY_UNAVAILABLE', 403)
        req = Request(self.base_url + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/invite',
                      data=json.dumps({'user_id': mxid}).encode(), method='POST',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                response.read(65536)
        except HTTPError as exc:
            raise upstream_error(exc, 'APPLICATION_INVITE_FAILED', 409) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def address(self, mxid):
        if not isinstance(mxid, str) or not mxid.startswith("@") or ":" not in mxid:
            return None
        address, server = mxid[1:].split(":", 1)
        if server != self.server_name or not is_account_address(address) or self.subject_kind(address) != "person":
            return None
        return address

    def account(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", token):
            raise OrgError("LOGIN_REQUIRED", 401)
        who = self.transport("/account/whoami", token)
        mxid = who.get("user_id") if isinstance(who, dict) else None
        address = self.address(mxid)
        if not address or who.get("is_guest", False):
            raise OrgError("IDENTITY_UNAVAILABLE", 403)
        return address

    def identity(self, token, room_id):
        if not isinstance(room_id, str) or not re.fullmatch(r"![^\s/?#\\\x00-\x1f]{1,254}", room_id):
            raise OrgError("INVALID_WORKSPACE")
        return self.account(token)

    def leave(self, token, room):
        req = Request(self.base_url + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/leave',
                      data=b'{}', method='POST',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                response.read(65536)
        except HTTPError as exc:
            raise upstream_error(exc) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def remove_member(self, token, room, member):
        req = Request(self.base_url + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/kick',
                      data=json.dumps({'user_id': member}).encode(), method='POST',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
                response.read(65536)
        except HTTPError as exc:
            raise upstream_error(exc) from None
        except (URLError, OSError, ValueError):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503) from None

    def verify(self, token, room_id):
        address = self.identity(token, room_id)
        return self._observe_member(token, room_id, address)

    def _observe_member(self, token, room_id, address):
        # Host-only observation using an independently verified service session.
        # This checks a grantor's present rights; it does not authenticate them.
        if self.subject_kind(address) != 'person':
            raise OrgError('FORBIDDEN', 403)
        mxid = '@' + address + ':' + self.server_name
        joined = self.transport("/joined_rooms", token)
        if not isinstance(joined, dict) or room_id not in joined.get("joined_rooms", []):
            raise OrgError("FORBIDDEN", 403)
        events = self.transport("/rooms/" + quote(room_id, safe="") + "/state", token)
        if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
            raise OrgError("WORKSPACE_UNAVAILABLE", 503)
        state = {(e.get("type"), e.get("state_key")): e for e in events}
        def content(kind, key=""):
            value = state.get((kind, key), {}).get("content", {})
            if not isinstance(value, dict):
                raise OrgError("WORKSPACE_UNAVAILABLE", 503)
            return value
        creation = content("m.room.create")
        if creation.get("type") != "m.space" or creation.get("co.guduu.kind") != "organization":
            raise OrgError("INVALID_WORKSPACE")
        if content("m.room.member", mxid).get("membership") != "join":
            raise OrgError("FORBIDDEN", 403)
        powers = content("m.room.power_levels")
        def integer(value):
            if type(value) is not int:
                raise OrgError("WORKSPACE_UNAVAILABLE", 503)
            return value
        users, thresholds = powers.get("users", {}), powers.get("events", {})
        if not isinstance(users, dict) or not isinstance(thresholds, dict):
            raise OrgError("WORKSPACE_UNAVAILABLE", 503)
        level = integer(users.get(mxid, powers.get("users_default", 0)))
        required = max(integer(thresholds.get("m.room.power_levels", powers.get("state_default", 50))), 50)
        members = [e for e in events if e.get("type") == "m.room.member"
                   and isinstance(e.get("content"), dict) and e["content"].get("membership") == "join"]
        unresolved = sum(self.address(e.get("state_key")) is None for e in members)
        # Hash relevant event identities and contents; responses never expose full private state.
        relevant = [{k: e.get(k) for k in ("type", "state_key", "event_id", "sender", "content")} for e in events if e.get("type") in {
            "m.room.create", "m.room.name", "m.room.member", "m.room.power_levels", "m.space.child"}]
        digest = hashlib.sha256(json.dumps(sorted(relevant, key=lambda e: (e.get("type", ""), e.get("state_key", ""))),
                                         sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        # Check current membership again: historical state access alone isn't authorization.
        current = self.transport("/joined_rooms", token)
        if not isinstance(current, dict) or room_id not in current.get("joined_rooms", []):
            raise OrgError("FORBIDDEN", 403)
        return {"address": address, "room_id": room_id, "manager": level >= required,
                "membership_event": state.get(('m.room.member', mxid), {}).get('event_id'),
                "power_event": state.get(('m.room.power_levels', ''), {}).get('event_id'),
                "member_count": len(members), "unresolved_count": unresolved, "fingerprint": digest}


class WorkspaceAssociations:
    def __init__(self, service, verifier):
        self.service, self.verifier = service, verifier

    def inspect(self, token, room_id, *, prepare=False, fingerprint=None):
        verified = self.verifier.verify(token, room_id)
        match = (workspace_link.c.namespace == self.service.namespace,
                 workspace_link.c.server_name == self.verifier.server_name,
                 workspace_link.c.room_id == room_id)
        if prepare:
            if not verified["manager"]:
                raise OrgError("FORBIDDEN", 403)
            if verified["unresolved_count"]:
                raise OrgError("MEMBER_IDENTITY_UNRESOLVED", 409)
            if fingerprint != verified["fingerprint"]:
                raise OrgError("WORKSPACE_CHANGED", 409)
        with self.service.engine.connect() as conn:
            row = conn.execute(select(workspace_link).where(*match)).mappings().first()
        if prepare and row is None:
            try:
                with self.service.engine.begin() as conn:
                    conn.execute(insert(workspace_link).values(
                        namespace=self.service.namespace, server_name=self.verifier.server_name,
                        room_id=room_id, organization_id=uuid.uuid4().hex,
                        prepared_by=verified["address"], prepared_at=int(self.service.clock()),
                        fingerprint=verified["fingerprint"], status="prepared"))
            except IntegrityError:
                # A simultaneous acknowledged association can only win the same unique workspace key.
                with self.service.engine.connect() as conn:
                    if not conn.execute(select(workspace_link).where(*match)).first():
                        raise
            with self.service.engine.connect() as conn:
                row = conn.execute(select(workspace_link).where(*match)).mappings().one()
        return {"status": "prepared" if row else "unlinked",
                "organization_id": row["organization_id"] if row else None,
                "can_prepare": verified["manager"] and verified["unresolved_count"] == 0 and row is None,
                "manager": verified["manager"], "member_count": verified["member_count"],
                "unresolved_count": verified["unresolved_count"], "fingerprint": verified["fingerprint"],
                "changed": bool(row and row["fingerprint"] != verified["fingerprint"]),
                "managed": False}
