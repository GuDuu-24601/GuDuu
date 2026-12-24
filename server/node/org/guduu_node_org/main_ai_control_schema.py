# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit additive tables for Main AI authority, supervisor and connectors.

Never created on import, startup or GET. Until an operator installs them the
HTTP routes answer 503 ``*_UNAVAILABLE`` so clients keep the features grey.
Every ``document`` column is AES-GCM sealed with row-bound associated data.
"""
from sqlalchemy import MetaData, Table, Column, String, Text, BigInteger
from .channel_ai_schema import scope

metadata = MetaData()

escalations = Table('org_main_ai_escalation', metadata, *scope(),
    Column('id', String(32), primary_key=True), Column('actor', String(44), nullable=False),
    Column('binding', String(64), nullable=False), Column('state', String(24), nullable=False),
    Column('capability', String(64), nullable=False),
    Column('created_at', BigInteger, nullable=False), Column('updated_at', BigInteger, nullable=False),
    Column('document', Text, nullable=False))

capability_grants = Table('org_channel_capability_grant', metadata, *scope(),
    Column('capability', String(64), primary_key=True), Column('actor', String(44), nullable=False),
    Column('binding', String(64), nullable=False), Column('state', String(24), nullable=False),
    Column('updated_at', BigInteger, nullable=False), Column('document', Text, nullable=False))

authority_policies = Table('org_main_ai_policy', metadata,
    Column('namespace', String(128), primary_key=True), Column('server_name', String(255), primary_key=True),
    Column('actor', String(44), primary_key=True), Column('updated_at', BigInteger, nullable=False),
    Column('document', Text, nullable=False))

AUTHORITY_TABLES = (escalations, capability_grants, authority_policies)


def install_authority(engine):
    """Explicit additive migration for Main AI escalations, grants and policies."""
    for table in AUTHORITY_TABLES:
        table.create(engine, checkfirst=True)


# One watch per manager and channel: managers never overwrite each other's watch.
watch_rules = Table('org_main_ai_watch', metadata, *scope(),
    Column('actor', String(44), primary_key=True), Column('binding', String(64), nullable=False),
    Column('source_type', String(32), nullable=False), Column('enabled', BigInteger, nullable=False),
    Column('interval_seconds', BigInteger, nullable=False), Column('next_check_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False), Column('document', Text, nullable=False))

attention_items = Table('org_main_ai_attention', metadata, *scope(),
    Column('id', String(32), primary_key=True), Column('actor', String(44), nullable=False),
    Column('binding', String(64), nullable=False), Column('state', String(24), nullable=False),
    Column('priority', String(24), nullable=False), Column('category', String(32), nullable=False),
    Column('dedupe_key', String(64), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('updated_at', BigInteger, nullable=False), Column('snooze_until', BigInteger, nullable=False),
    Column('document', Text, nullable=False))

SUPERVISOR_TABLES = (watch_rules, attention_items)


def install_supervisor(engine):
    """Explicit additive migration for watch rules and the attention inbox.

    Policies are stored with the authority tables, so those are installed too.
    """
    install_authority(engine)
    for table in SUPERVISOR_TABLES:
        table.create(engine, checkfirst=True)


connectors = Table('org_main_ai_connector', metadata,
    Column('namespace', String(128), primary_key=True), Column('server_name', String(255), primary_key=True),
    Column('actor', String(44), primary_key=True), Column('connector_id', String(64), primary_key=True),
    Column('state', String(24), nullable=False), Column('updated_at', BigInteger, nullable=False),
    Column('document', Text, nullable=False))


def install_connectors(engine):
    """Explicit additive migration for encrypted account-level Main AI connectors."""
    connectors.create(engine, checkfirst=True)
