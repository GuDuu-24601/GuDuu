# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit installation only; no automatic migration of existing databases."""
from sqlalchemy import (MetaData, Table, Column, String, Integer, BigInteger, Boolean,
                        Text, LargeBinary, ForeignKeyConstraint, UniqueConstraint, CheckConstraint, Index, inspect)

metadata = MetaData()
department_automation_job = Table(
    'org_department_automation_job', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('channel', String(255), nullable=False),
    Column('revision', String(32), nullable=False),
    Column('grantor', String(44), nullable=False),
    Column('department', String(36), nullable=False),
    Column('target', String(255), nullable=False),
    Column('action', String(16), nullable=False),
    Column('before_event', String(255), nullable=False),
    Column('fingerprint', String(64), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    CheckConstraint("action IN ('invite', 'remove')"),
    CheckConstraint("status IN ('uncertain', 'observed', 'cancelled')"),
)
Index('org_department_job_pending', department_automation_job.c.namespace,
      department_automation_job.c.server_name, department_automation_job.c.room_id,
      department_automation_job.c.status)
department_robot_enrollment = Table(
    'org_department_robot_enrollment', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('channel', String(255), nullable=False),
    Column('address', String(44), nullable=False),
    Column('target_room', String(255), nullable=False),
    Column('action', String(16), nullable=False),
    Column('before_event', String(255), nullable=False),
    Column('expected', Text, nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    CheckConstraint("action IN ('invite', 'join', 'power')"),
    CheckConstraint("status IN ('uncertain', 'observed', 'cancelled')"),
)
Index('org_robot_enrollment_pending', department_robot_enrollment.c.namespace,
      department_robot_enrollment.c.server_name, department_robot_enrollment.c.room_id,
      department_robot_enrollment.c.status)
organization = Table(
    "org_organization", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("id", String(40), primary_key=True),
    Column("name", String(80), nullable=False),
    Column("creator", String(44), nullable=False),
    Column("request_id", String(64), nullable=False),
    Column("request_digest", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    UniqueConstraint("namespace", "creator", "request_id"),
)
member = Table(
    "org_member", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("org_id", String(40), primary_key=True),
    Column("id", String(40), primary_key=True),
    Column("subject", String(44), nullable=False),
    Column("role", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("joined_at", BigInteger, nullable=False),
    # No weight or share is inferred from role. A future policy supplies these references.
    Column("voting_rule_ref", String(256), nullable=True),
    Column("revenue_rule_ref", String(256), nullable=True),
    ForeignKeyConstraint(["namespace", "org_id"], ["org_organization.namespace", "org_organization.id"]),
)
invitation = Table(
    "org_invitation", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("org_id", String(40), primary_key=True),
    Column("id", String(40), primary_key=True),
    Column("invitee", String(44), nullable=False),
    Column("invited_by", String(44), nullable=False),
    Column("status", String(16), nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    ForeignKeyConstraint(["namespace", "org_id"], ["org_organization.namespace", "org_organization.id"]),
)
delegation = Table(
    "org_delegation", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("org_id", String(40), primary_key=True),
    Column("id", String(40), primary_key=True),
    Column("member_id", String(40), nullable=False),
    Column("agent", String(44), nullable=False),
    Column("operations", Text, nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("status", String(16), nullable=False),
    ForeignKeyConstraint(["namespace", "org_id", "member_id"], ["org_member.namespace", "org_member.org_id", "org_member.id"]),
)
handover = Table(
    "org_handover", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("org_id", String(40), primary_key=True),
    Column("id", String(40), primary_key=True),
    Column("from_member_id", String(40), nullable=False),
    Column("to_member_id", String(40), nullable=False),
    Column("status", String(16), nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    ForeignKeyConstraint(["namespace", "org_id", "from_member_id"], ["org_member.namespace", "org_member.org_id", "org_member.id"]),
    ForeignKeyConstraint(["namespace", "org_id", "to_member_id"], ["org_member.namespace", "org_member.org_id", "org_member.id"]),
)
audit = Table(
    "org_audit", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("org_id", String(40), primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("actor", String(44), nullable=False),
    Column("acting_for", String(44), nullable=True),
    Column("event", String(40), nullable=False),
    Column("target", String(64), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    ForeignKeyConstraint(["namespace", "org_id"], ["org_organization.namespace", "org_organization.id"]),
)


def validate_schema(engine):
    inspector = inspect(engine)
    for table in metadata.sorted_tables:
        # Reviews are opt-in; the host validates this table when enabling them.
        if table.name == 'org_workspace_task_review' and not inspector.has_table(table.name):
            continue
        if not inspector.has_table(table.name):
            raise RuntimeError(f"Organization schema missing: {table.name}; install explicitly")
        if set(table.columns.keys()) - {col["name"] for col in inspector.get_columns(table.name)}:
            raise RuntimeError(f"Organization schema incomplete: {table.name}")


def install_schema(engine):
    metadata.create_all(engine)
    validate_schema(engine)

# Application codes create review requests, never membership or governance grants.
workspace_invite_code = Table(
    'org_workspace_invite_code', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('digest', String(64), nullable=False),
    Column('name', String(80), nullable=False),
    Column('created_by', String(44), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('capacity', Integer, nullable=False),
    Column('used', Integer, nullable=False),
    Column('status', String(16), nullable=False),
    UniqueConstraint('namespace', 'server_name', 'digest'),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)
workspace_join_application = Table(
    'org_workspace_join_application', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('code_id', String(32), nullable=False),
    Column('applicant', String(44), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    Column('reviewed_by', String(44), nullable=False),
    UniqueConstraint('namespace', 'server_name', 'room_id', 'code_id', 'applicant'),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'code_id'],
                         ['org_workspace_invite_code.namespace', 'org_workspace_invite_code.server_name',
                          'org_workspace_invite_code.room_id', 'org_workspace_invite_code.id']),
)

# Reserved canonical ID only. No memberships or privileges derive from this record.
workspace_link = Table(
    "org_workspace_link", metadata,
    Column("namespace", String(128), primary_key=True),
    Column("server_name", String(255), primary_key=True),
    Column("room_id", String(255), primary_key=True),
    Column("organization_id", String(40), nullable=False),
    Column("prepared_by", String(44), nullable=False),
    Column("prepared_at", BigInteger, nullable=False),
    Column("fingerprint", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    UniqueConstraint("namespace", "organization_id"),
)

workspace_handover = Table(
    'org_workspace_handover', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(40), primary_key=True),
    Column('sender', String(44), nullable=False),
    Column('recipient', String(44), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('completed_rooms', Integer, nullable=False),
    Column('plan', Text, nullable=False),
    Column('organization_fingerprint', String(64), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

workspace_exit = Table(
    'org_workspace_exit', metadata,
    Column('id', String(40), nullable=False),
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('subject', String(44), primary_key=True),
    Column('status', String(16), nullable=False),
    Column('plan', Text, nullable=False),
    Column('completed_rooms', Integer, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

workspace_delegation = Table(
    'org_workspace_delegation', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(40), primary_key=True),
    Column('subject', String(44), nullable=False),
    Column('agent', String(44), nullable=False),
    Column('kind', String(16), nullable=False),
    Column('membership_event', String(255), nullable=False),
    Column('power_event', String(255), nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('status', String(16), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

workspace_removal = Table(
    'org_workspace_removal', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(40), primary_key=True),
    Column('actor', String(44), nullable=False),
    Column('target', String(44), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('completed_rooms', Integer, nullable=False),
    Column('plan', Text, nullable=False),
    Column('stopped_by', String(44), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)


workspace_audit = Table(
    'org_workspace_audit', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('actor', String(44), nullable=False),
    Column('action', String(48), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
    Index('org_workspace_audit_page', 'namespace', 'server_name', 'room_id', 'created_at', 'id'),
)


workspace_channel_archive = Table(
    'org_workspace_channel_archive', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('id', String(32), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('status', String(24), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('plan', Text, nullable=False),
    Column('archive_event', String(255), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)


# Reserved metadata for independent references. No default grant or HTTP writer.

workspace_department_sync = Table(
    'org_workspace_department_sync', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('department', String(36), primary_key=True),
    Column('channel', String(255), nullable=False),
    Column('id', String(32), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('status', String(16), nullable=False),
    Column('completed', Integer, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('plan', Text, nullable=False),
    UniqueConstraint('namespace', 'server_name', 'room_id', 'channel'),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)


workspace_admin_role = Table(
    'org_workspace_admin_role', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('revision', String(32), nullable=False),
    Column('definition', Text, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

# Recovery receipts survive restore so stale cleanup jobs cannot target a new cycle.
workspace_channel_retention = Table(
    'org_workspace_channel_retention', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('id', String(32), nullable=False),
    Column('revision', String(32), nullable=False),
    Column('status', String(24), nullable=False),
    Column('requested_at', BigInteger, nullable=False),
    Column('recover_until', BigInteger, nullable=False),
    Column('evidence', Text, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
    CheckConstraint("status IN ('recoverable', 'restored', 'purge_uncertain', 'purged')", name='org_retention_status'),
)

# Short-lived worker liveness, scoped to the same node as its recovery receipts.

# Immutable, channel-owned files; no cross-channel object deduplication.

# Operator review is independent of deletion receipts; retained never means destroyed.

# Cancellation of genuinely unknown authentication is distinct from success recovery.


workspace_ai_settings = Table(
    'org_workspace_ai_settings', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('revision', String(32), nullable=False),
    Column('mode', String(16), nullable=False),
    Column('endpoint', Text, nullable=False),
    Column('model', String(200), nullable=False),
    Column('secret', Text, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

# One durable task per organization channel. No task state is client-authored Matrix state.
workspace_channel_task = Table(
    'org_workspace_channel_task', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), nullable=False),
    Column('status', String(24), nullable=False),
    Column('definition', Text, nullable=False),
    Column('bindings', Text, nullable=False),
    Column('delivery', Text, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id'],
                         ['org_workspace_link.namespace', 'org_workspace_link.server_name', 'org_workspace_link.room_id']),
)

workspace_task_event = Table(
    'org_workspace_task_event', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('request_id', String(36), primary_key=True),
    Column('request_hash', String(64), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('action', String(24), nullable=False),
    Column('status', String(24), nullable=False),
    Column('note', Text, nullable=False),
    Column('revision', String(32), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('sequence', Integer, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)


workspace_task_plan = Table(
    'org_workspace_task_plan', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), primary_key=True),
    Column('ai_revision', String(32), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('status', String(24), nullable=False),
    Column('plan', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)

# Verified platform lease references; no private keys or user tokens.
workspace_ai_permit = Table(
    'org_workspace_ai_permit', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('request_id', String(64), primary_key=True),
    Column('document', Text, nullable=False),
)

# Per-task planning model choice. No credentials, prompts or execution authority.
workspace_task_ai_choice = Table(
    'org_workspace_task_ai_choice', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), primary_key=True),
    Column('choice_revision', String(32), nullable=False),
    Column('mode', String(16), nullable=False),
    Column('model', String(200), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)

# Bounded document workflow; no shell, network tools or persisted user credentials.
workspace_task_run = Table(
    'org_workspace_task_document_run', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), primary_key=True),
    Column('version', String(32), nullable=False),
    Column('ai_revision', String(32), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('status', String(24), nullable=False),
    Column('document', Text, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)

# Task notifications carry event metadata only; never task content or credentials.
workspace_task_notification = Table(
    'org_workspace_task_notification', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('id', String(64), primary_key=True),
    Column('room_id', String(255), nullable=False),
    Column('channel', String(255), nullable=False),
    Column('recipient', String(44), nullable=False),
    Column('binding', Text, nullable=False),
    Column('kind', String(24), nullable=False),
    Column('revision', String(32), nullable=False),
    Column('created_at', BigInteger, nullable=False),
)

# Separate document-stage routing; explicit installation before enabling the host.
workspace_task_document_choice = Table(
    'org_workspace_task_document_choice', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), primary_key=True),
    Column('choice_revision', String(32), nullable=False),
    Column('mode', String(16), nullable=False),
    Column('model', String(200), nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)

# Advisory review only; explicitly install before enabling a review host.
workspace_task_review = Table(
    'org_workspace_task_review', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('revision', String(32), primary_key=True),
    Column('version', String(32), nullable=False),
    Column('run_version', String(32), nullable=False),
    Column('input_digest', String(64), nullable=False),
    Column('ai_revision', String(32), nullable=False),
    Column('model', String(200), nullable=False),
    Column('mode', String(16), nullable=False),
    Column('status', String(24), nullable=False),
    Column('result', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    ForeignKeyConstraint(['namespace', 'server_name', 'room_id', 'channel'],
                         ['org_workspace_channel_task.namespace', 'org_workspace_channel_task.server_name',
                          'org_workspace_channel_task.room_id', 'org_workspace_channel_task.channel']),
)

# Channel-scoped invitations. Codes never contain a credential or grant workspace access.
channel_invite_link = Table(
    'org_channel_invite_link', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('digest', String(64), nullable=False),
    Column('name', String(80), nullable=False),
    Column('created_by', String(44), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('capacity', Integer, nullable=False),
    Column('used', Integer, nullable=False),
    Column('mode', String(16), nullable=False),
    Column('status', String(16), nullable=False),
    Column('authority', Text, nullable=False),
    UniqueConstraint('namespace', 'server_name', 'digest'),
)
channel_invite_use = Table(
    'org_channel_invite_use', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('link_id', String(32), nullable=False),
    Column('applicant', String(44), nullable=False),
    Column('membership_event', String(255), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    UniqueConstraint('namespace', 'server_name', 'room_id', 'channel', 'link_id', 'applicant'),
)
channel_invite_policy = Table(
    'org_channel_invite_policy', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('paused', Boolean, nullable=False),
)
