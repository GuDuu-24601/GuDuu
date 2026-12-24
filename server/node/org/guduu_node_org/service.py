# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Organization setup domain. Actor identities MUST come from verified host authentication.

Namespace and active-subject resolver are supplied by the trusted host, never request data.
Mutations claim the organization revision before checking/changing members so concurrent
revocations and delegations cannot race within this service. No external tool execution here.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import select, insert, update, and_, or_
from sqlalchemy.exc import IntegrityError
from guduu_identity.address import is_account_address
from . import schema as s

READ = "org.read"
RENAME = "org.rename"
INVITE = "members.invite"
REMOVE = "members.remove"
INITIALIZER_OPERATIONS = frozenset({READ, RENAME, INVITE, REMOVE})
MEMBER_OPERATIONS = frozenset({READ})


class OrgError(RuntimeError):
    def __init__(self, code: str, status: int = 400, *, retry_after: int | None = None):
        super().__init__(code)
        self.code, self.status = code, status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Actor:
    subject: str
    acting_for: str | None = None


def _id():
    return uuid.uuid4().hex


def _text(value, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise OrgError("INVALID_TEXT")
    return value.strip()


class OrganizationService:
    def __init__(self, engine, *, namespace: str, subject_kind: Callable[[str], str | None], clock=time.time):
        s.validate_schema(engine)
        self.engine = engine
        self.namespace = _text(namespace, 128)
        self.subject_kind = subject_kind
        self.clock = clock

    def _scope(self, table, org_id):
        column = table.c.id if table is s.organization else table.c.org_id
        return and_(table.c.namespace == self.namespace, column == org_id)

    def _identity(self, subject):
        if not is_account_address(subject) or self.subject_kind(subject) not in {"person", "ai"}:
            raise OrgError("IDENTITY_UNAVAILABLE", 403)

    def _actor(self, actor):
        self._identity(actor.subject)
        if actor.acting_for is not None:
            self._identity(actor.acting_for)
            if self.subject_kind(actor.subject) != "ai" or self.subject_kind(actor.acting_for) != "person":
                raise OrgError("INVALID_DELEGATION_IDENTITY", 403)
        elif self.subject_kind(actor.subject) != "person":
            raise OrgError("DELEGATION_REQUIRED", 403)

    def _direct(self, actor):
        self._actor(actor)
        if actor.acting_for is not None:
            raise OrgError("DIRECT_USER_REQUIRED", 403)

    def _org(self, conn, org_id):
        row = conn.execute(select(s.organization).where(self._scope(s.organization, org_id))).mappings().first()
        if row is None:
            raise OrgError("NOT_FOUND", 404)
        return row

    def _member(self, conn, org_id, subject):
        return conn.execute(select(s.member).where(
            self._scope(s.member, org_id), s.member.c.subject == subject,
            s.member.c.status == "active",
        )).mappings().first()

    def _permission(self, conn, actor, org_id, operation):
        self._actor(actor)
        org = self._org(conn, org_id)
        if org["status"] != "setup":
            raise OrgError("ORGANIZATION_UNAVAILABLE", 403)
        member = self._member(conn, org_id, actor.acting_for or actor.subject)
        permissions = {"initializer": INITIALIZER_OPERATIONS, "member": MEMBER_OPERATIONS}.get(
            member["role"] if member else None, frozenset()
        )
        if not member or operation not in permissions:
            raise OrgError("FORBIDDEN", 403)
        if actor.acting_for is not None:
            grants = conn.execute(select(s.delegation).where(
                self._scope(s.delegation, org_id), s.delegation.c.member_id == member["id"],
                s.delegation.c.agent == actor.subject, s.delegation.c.status == "active",
                s.delegation.c.expires_at > int(self.clock()),
            )).mappings()
            if not any(operation in json.loads(grant["operations"]) for grant in grants):
                raise OrgError("DELEGATION_REQUIRED", 403)
        return member

    def authorize(self, actor, org_id, operation):
        """Point-in-time check, not a reusable execution permit."""
        with self.engine.connect() as conn:
            self._permission(conn, actor, org_id, operation)
        return True

    @contextmanager
    def _change(self, actor, org_id, expected_revision, operation=None):
        self._actor(actor)
        if type(expected_revision) is not int or expected_revision < 1:
            raise OrgError("INVALID_REVISION")
        with self.engine.begin() as conn:
            # Avoid disclosing the current revision to outsiders before their scope check.
            if operation:
                self._permission(conn, actor, org_id, operation)
            result = conn.execute(update(s.organization).where(
                self._scope(s.organization, org_id), s.organization.c.revision == expected_revision,
                s.organization.c.status == "setup",
            ).values(revision=expected_revision + 1))
            if result.rowcount != 1:
                raise OrgError("REVISION_CONFLICT", 409)
            if operation:
                self._permission(conn, actor, org_id, operation)
            yield conn, expected_revision + 1

    def _event(self, conn, actor, org_id, revision, event, target):
        conn.execute(insert(s.audit).values(
            namespace=self.namespace, org_id=org_id, revision=revision, actor=actor.subject,
            acting_for=actor.acting_for, event=event, target=target, created_at=int(self.clock()),
        ))

    def create(self, actor, name, request_id):
        self._direct(actor)
        name = _text(name, 80)
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", request_id):
            raise OrgError("INVALID_REQUEST_ID")
        digest = hashlib.sha256(name.encode()).hexdigest()
        match = and_(s.organization.c.namespace == self.namespace, s.organization.c.creator == actor.subject,
                     s.organization.c.request_id == request_id)

        def existing(conn):
            row = conn.execute(select(s.organization).where(match)).mappings().first()
            if row:
                if row["request_digest"] != digest:
                    raise OrgError("REQUEST_REUSED", 409)
                return row["id"]
            return None

        try:
            with self.engine.begin() as conn:
                found = existing(conn)
                if found:
                    return found
                org_id = _id()
                conn.execute(insert(s.organization).values(
                    namespace=self.namespace, id=org_id, name=name, creator=actor.subject,
                    request_id=request_id, request_digest=digest, status="setup", revision=1,
                    created_at=int(self.clock()),
                ))
                conn.execute(insert(s.member).values(
                    namespace=self.namespace, org_id=org_id, id=_id(), subject=actor.subject,
                    role="initializer", status="active", joined_at=int(self.clock()),
                ))
                self._event(conn, actor, org_id, 1, "organization.created", org_id)
                return org_id
        except IntegrityError:
            with self.engine.connect() as conn:
                found = existing(conn)
                if found:
                    return found
            raise

    def list_organizations(self, actor):
        self._direct(actor)
        with self.engine.connect() as conn:
            rows = conn.execute(select(s.organization.c.id, s.organization.c.name, s.organization.c.revision).join(
                s.member, and_(s.member.c.namespace == s.organization.c.namespace,
                               s.member.c.org_id == s.organization.c.id)
            ).where(s.organization.c.namespace == self.namespace, s.member.c.subject == actor.subject,
                    s.member.c.status == "active").order_by(s.organization.c.created_at, s.organization.c.id)).mappings()
            return [dict(row) for row in rows]

    def view(self, actor, org_id):
        with self.engine.connect() as conn:
            member = self._permission(conn, actor, org_id, READ)
            org = self._org(conn, org_id)
            data = {key: org[key] for key in ("id", "name", "status", "revision")}
            data["role"] = member["role"]
            data["member_id"] = member["id"]
            data["members"] = [dict(row) for row in conn.execute(select(s.member).where(
                self._scope(s.member, org_id)).order_by(s.member.c.joined_at, s.member.c.id)).mappings()]
            # Only your own grants are visible, even to the initializer.
            data["delegations"] = [dict(row) for row in conn.execute(select(s.delegation).where(
                self._scope(s.delegation, org_id), s.delegation.c.member_id == member["id"]
            )).mappings()]
            for grant in data["delegations"]:
                if grant["status"] == "active" and grant["expires_at"] <= int(self.clock()):
                    grant["status"] = "expired"
            data["sent_invitations"] = []
            if member["role"] == "initializer" and actor.acting_for is None:
                data["sent_invitations"] = [dict(row) for row in conn.execute(select(s.invitation).where(
                    self._scope(s.invitation, org_id)
                ).order_by(s.invitation.c.expires_at.desc(), s.invitation.c.id)).mappings()]
                for invitation in data["sent_invitations"]:
                    if invitation["status"] == "pending" and invitation["expires_at"] <= int(self.clock()):
                        invitation["status"] = "expired"
            data["handovers"] = []
            if actor.acting_for is None:
                data["handovers"] = [dict(row) for row in conn.execute(select(s.handover).where(
                    self._scope(s.handover, org_id), or_(s.handover.c.from_member_id == member["id"],
                                                      s.handover.c.to_member_id == member["id"]),
                ).order_by(s.handover.c.expires_at.desc(), s.handover.c.id)).mappings()]
                for handover in data["handovers"]:
                    if handover["status"] == "pending" and handover["expires_at"] <= int(self.clock()):
                        handover["status"] = "expired"
            return data

    def rename(self, actor, org_id, revision, name):
        name = _text(name, 80)
        with self._change(actor, org_id, revision, RENAME) as (conn, new_revision):
            conn.execute(update(s.organization).where(self._scope(s.organization, org_id)).values(name=name))
            self._event(conn, actor, org_id, new_revision, "organization.renamed", org_id)

    def invite(self, actor, org_id, revision, invitee):
        self._identity(invitee)
        if self.subject_kind(invitee) != "person":
            raise OrgError("PERSON_IDENTITY_REQUIRED")
        with self._change(actor, org_id, revision, INVITE) as (conn, new_revision):
            if self._member(conn, org_id, invitee):
                raise OrgError("ALREADY_MEMBER", 409)
            current = conn.execute(select(s.invitation.c.id).where(
                self._scope(s.invitation, org_id), s.invitation.c.invitee == invitee,
                s.invitation.c.status == "pending", s.invitation.c.expires_at > int(self.clock()),
            )).first()
            if current:
                raise OrgError("ALREADY_INVITED", 409)
            invite_id = _id()
            conn.execute(insert(s.invitation).values(
                namespace=self.namespace, org_id=org_id, id=invite_id, invitee=invitee,
                invited_by=actor.acting_for or actor.subject, status="pending", expires_at=int(self.clock()) + 604800,
            ))
            self._event(conn, actor, org_id, new_revision, "member.invited", invite_id)
            return invite_id

    def invitations(self, actor):
        self._direct(actor)
        with self.engine.connect() as conn:
            rows = conn.execute(select(s.invitation.c.id, s.invitation.c.org_id, s.organization.c.name,
                                       s.organization.c.revision, s.invitation.c.expires_at).join(
                s.organization, and_(s.invitation.c.namespace == s.organization.c.namespace,
                                     s.invitation.c.org_id == s.organization.c.id)
            ).where(s.invitation.c.namespace == self.namespace, s.invitation.c.invitee == actor.subject,
                    s.invitation.c.status == "pending", s.invitation.c.expires_at > int(self.clock()),
                    s.organization.c.status == "setup")).mappings()
            return [dict(row) for row in rows]

    def cancel_invitation(self, actor, org_id, revision, invite_id):
        """The current setup administrator can withdraw a still-pending invitation."""
        self._direct(actor)
        with self._change(actor, org_id, revision, INVITE) as (conn, new_revision):
            result = conn.execute(update(s.invitation).where(
                self._scope(s.invitation, org_id), s.invitation.c.id == invite_id,
                s.invitation.c.status == "pending", s.invitation.c.expires_at > int(self.clock()),
            ).values(status="cancelled"))
            if result.rowcount != 1:
                raise OrgError("INVITATION_UNAVAILABLE", 409)
            self._event(conn, actor, org_id, new_revision, "invitation.cancelled", invite_id)

    def respond(self, actor, org_id, revision, invite_id, *, accept):
        self._direct(actor)
        if type(accept) is not bool:
            raise OrgError("INVALID_RESPONSE")
        with self._change(actor, org_id, revision) as (conn, new_revision):
            invite = conn.execute(select(s.invitation).where(
                self._scope(s.invitation, org_id), s.invitation.c.id == invite_id,
                s.invitation.c.invitee == actor.subject, s.invitation.c.status == "pending",
                s.invitation.c.expires_at > int(self.clock()),
            )).mappings().first()
            if not invite:
                raise OrgError("INVITATION_UNAVAILABLE", 403)
            # An invitation is no longer valid if its author lost invitation rights.
            self._permission(conn, Actor(invite["invited_by"]), org_id, INVITE)
            if accept:
                if self._member(conn, org_id, actor.subject):
                    raise OrgError("ALREADY_MEMBER", 409)
                conn.execute(insert(s.member).values(
                    namespace=self.namespace, org_id=org_id, id=_id(), subject=actor.subject,
                    role="member", status="active", joined_at=int(self.clock()),
                ))
            conn.execute(update(s.invitation).where(self._scope(s.invitation, org_id),
                         s.invitation.c.id == invite_id).values(status="accepted" if accept else "declined"))
            self._event(conn, actor, org_id, new_revision, "invitation.accepted" if accept else "invitation.declined", invite_id)

    def remove(self, actor, org_id, revision, member_id):
        with self._change(actor, org_id, revision, REMOVE) as (conn, new_revision):
            target = conn.execute(select(s.member).where(self._scope(s.member, org_id),
                                  s.member.c.id == member_id, s.member.c.status == "active")).mappings().first()
            if not target:
                raise OrgError("MEMBER_UNAVAILABLE", 404)
            if target["role"] == "initializer":
                raise OrgError("INITIALIZER_TRANSFER_REQUIRED", 409)
            self._end_membership(conn, org_id, target)
            self._event(conn, actor, org_id, new_revision, "member.removed", member_id)

    def _local_rights(self, member):
        # This setup workflow cannot resolve governance or economic entitlements.
        # Retain the records and require the future rule-specific exit workflow.
        if member["voting_rule_ref"] is not None or member["revenue_rule_ref"] is not None:
            raise OrgError("RIGHTS_REVIEW_REQUIRED", 409)

    def _end_membership(self, conn, org_id, member):
        self._local_rights(member)
        conn.execute(update(s.member).where(self._scope(s.member, org_id),
                     s.member.c.id == member["id"]).values(status="left"))
        conn.execute(update(s.delegation).where(self._scope(s.delegation, org_id),
                     s.delegation.c.member_id == member["id"],
                     s.delegation.c.status == "active").values(status="revoked"))
        conn.execute(update(s.handover).where(self._scope(s.handover, org_id),
                     s.handover.c.to_member_id == member["id"],
                     s.handover.c.status == "pending").values(status="cancelled"))

    def leave(self, actor, org_id, revision):
        self._direct(actor)
        with self._change(actor, org_id, revision, READ) as (conn, new_revision):
            member = self._member(conn, org_id, actor.subject)
            if member["role"] == "initializer":
                raise OrgError("INITIALIZER_TRANSFER_REQUIRED", 409)
            self._end_membership(conn, org_id, member)
            self._event(conn, actor, org_id, new_revision, "member.left", member["id"])

    def _initializer(self, conn, actor, org_id):
        member = self._permission(conn, actor, org_id, READ)
        if member["role"] != "initializer":
            raise OrgError("FORBIDDEN", 403)
        return member

    def offer_handover(self, actor, org_id, revision, to_member_id):
        self._direct(actor)
        with self._change(actor, org_id, revision, RENAME) as (conn, new_revision):
            sender = self._initializer(conn, actor, org_id)
            target = conn.execute(select(s.member).where(
                self._scope(s.member, org_id), s.member.c.id == to_member_id,
                s.member.c.status == "active", s.member.c.role == "member",
            )).mappings().first()
            if not target or self.subject_kind(target["subject"]) != "person":
                raise OrgError("HANDOVER_TARGET_UNAVAILABLE", 409)
            self._local_rights(sender)
            self._local_rights(target)
            pending = conn.execute(select(s.handover.c.id).where(
                self._scope(s.handover, org_id), s.handover.c.status == "pending",
                s.handover.c.expires_at > int(self.clock()),
            )).first()
            if pending:
                raise OrgError("HANDOVER_ALREADY_PENDING", 409)
            handover_id = _id()
            conn.execute(insert(s.handover).values(
                namespace=self.namespace, org_id=org_id, id=handover_id,
                from_member_id=sender["id"], to_member_id=target["id"], status="pending",
                expires_at=int(self.clock()) + 604800,
            ))
            self._event(conn, actor, org_id, new_revision, "handover.offered", handover_id)
            return handover_id

    def respond_handover(self, actor, org_id, revision, handover_id, *, response):
        self._direct(actor)
        if not isinstance(response, str) or response not in {"accept", "decline", "cancel"}:
            raise OrgError("INVALID_RESPONSE")
        with self._change(actor, org_id, revision, READ) as (conn, new_revision):
            member = self._member(conn, org_id, actor.subject)
            transfer = conn.execute(select(s.handover).where(
                self._scope(s.handover, org_id), s.handover.c.id == handover_id,
                s.handover.c.status == "pending", s.handover.c.expires_at > int(self.clock()),
            )).mappings().first()
            expected_member = "from_member_id" if response == "cancel" else "to_member_id"
            if not transfer or transfer[expected_member] != member["id"]:
                raise OrgError("HANDOVER_UNAVAILABLE", 409)
            if response == "cancel":
                self._initializer(conn, actor, org_id)
            if response == "accept":
                sender = conn.execute(select(s.member).where(
                    self._scope(s.member, org_id), s.member.c.id == transfer["from_member_id"],
                    s.member.c.status == "active", s.member.c.role == "initializer",
                )).mappings().first()
                if not sender or member["role"] != "member" or self.subject_kind(sender["subject"]) != "person":
                    raise OrgError("HANDOVER_UNAVAILABLE", 409)
                self._local_rights(sender)
                self._local_rights(member)
                # Both role changes, grant revocation and the receipt commit together.
                conn.execute(update(s.member).where(self._scope(s.member, org_id),
                             s.member.c.id == sender["id"]).values(role="member"))
                conn.execute(update(s.member).where(self._scope(s.member, org_id),
                             s.member.c.id == member["id"]).values(role="initializer"))
                conn.execute(update(s.delegation).where(self._scope(s.delegation, org_id),
                             s.delegation.c.member_id.in_([sender["id"], member["id"]]),
                             s.delegation.c.status == "active").values(status="revoked"))
                # Old invitations must not silently inherit a new administrator's approval.
                conn.execute(update(s.invitation).where(self._scope(s.invitation, org_id),
                             s.invitation.c.status == "pending").values(status="cancelled"))
            status = {"accept": "accepted", "decline": "declined", "cancel": "cancelled"}[response]
            conn.execute(update(s.handover).where(self._scope(s.handover, org_id),
                         s.handover.c.id == handover_id).values(status=status))
            self._event(conn, actor, org_id, new_revision, f"handover.{status}", handover_id)

    def delegate(self, actor, org_id, revision, agent, operations, expires_at):
        self._direct(actor)
        self._identity(agent)
        if self.subject_kind(agent) != "ai":
            raise OrgError("AI_IDENTITY_REQUIRED")
        if (not isinstance(operations, (list, tuple)) or not operations
                or not all(isinstance(op, str) for op in operations)
                or len(set(operations)) != len(operations) or len(operations) > 4):
            raise OrgError("INVALID_OPERATIONS")
        if type(expires_at) is not int or not int(self.clock()) < expires_at <= int(self.clock()) + 86400:
            raise OrgError("INVALID_EXPIRY")
        with self._change(actor, org_id, revision, READ) as (conn, new_revision):
            member = self._member(conn, org_id, actor.subject)
            for operation in operations:
                self._permission(conn, actor, org_id, operation)
            grant_id = _id()
            conn.execute(insert(s.delegation).values(
                namespace=self.namespace, org_id=org_id, id=grant_id, member_id=member["id"],
                agent=agent, operations=json.dumps(sorted(operations)), expires_at=expires_at, status="active",
            ))
            self._event(conn, actor, org_id, new_revision, "delegation.created", grant_id)
            return grant_id

    def revoke(self, actor, org_id, revision, grant_id):
        self._direct(actor)
        with self._change(actor, org_id, revision, READ) as (conn, new_revision):
            member = self._member(conn, org_id, actor.subject)
            result = conn.execute(update(s.delegation).where(self._scope(s.delegation, org_id),
                s.delegation.c.id == grant_id, s.delegation.c.member_id == member["id"],
                s.delegation.c.status == "active").values(status="revoked"))
            if result.rowcount != 1:
                raise OrgError("DELEGATION_UNAVAILABLE", 404)
            self._event(conn, actor, org_id, new_revision, "delegation.revoked", grant_id)

    def history(self, actor, org_id):
        with self.engine.connect() as conn:
            self._permission(conn, actor, org_id, READ)
            return [dict(row) for row in conn.execute(select(s.audit).where(
                self._scope(s.audit, org_id)).order_by(s.audit.c.revision)).mappings()]
