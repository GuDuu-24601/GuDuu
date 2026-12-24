# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit additive migration; tokens and task content are encrypted in document."""
from sqlalchemy import MetaData, Table, Column, String, Text, BigInteger
from .channel_ai_schema import scope
metadata=MetaData()
jobs=Table('org_personal_task_agent',metadata,*scope(),
    Column('id',String(32),primary_key=True),Column('actor',String(44),nullable=False),
    Column('binding',String(64),nullable=False),Column('state',String(24),nullable=False),
    Column('version',String(32),nullable=False),Column('updated_at',BigInteger,nullable=False),
    Column('document',Text,nullable=False))
health=Table('org_personal_task_agent_health',metadata,
    Column('namespace',String(128),primary_key=True),Column('server_name',String(255),primary_key=True),
    Column('updated_at',BigInteger,nullable=False))

# Installed by the existing explicit agent schema migration, never on GET.
inbox=Table('org_personal_task_inbox',metadata,*scope(),
    Column('id',String(32),primary_key=True),Column('actor',String(44),nullable=False),
    Column('binding',String(64),nullable=False),Column('state',String(24),nullable=False),
    Column('created_at',BigInteger,nullable=False),Column('document',Text,nullable=False))


def install_inbox(engine):
    """Explicit additive migration for an existing agent installation."""
    inbox.create(engine, checkfirst=True)
