# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicitly installed dispatch ledger; deliberately separate from default schema."""
from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text

metadata = MetaData()
dispatches = Table('org_workspace_task_dispatch', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True),
    Column('channel', String(255), primary_key=True),
    Column('id', String(32), primary_key=True),
    Column('version', String(32), nullable=False),
    Column('actor', String(44), nullable=False),
    Column('status', String(24), nullable=False),
    Column('document', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)
