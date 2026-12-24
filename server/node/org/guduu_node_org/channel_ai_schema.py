# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit installation only; channel conversations never reuse private tables."""
from sqlalchemy import MetaData, Table, Column, String, Text, BigInteger, Integer

metadata = MetaData()


def scope():
    return [Column('namespace', String(128), primary_key=True),
            Column('server_name', String(255), primary_key=True),
            Column('room_id', String(255), primary_key=True),
            Column('channel', String(255), primary_key=True)]


conversations = Table('org_channel_ai_conversation', metadata, *scope(),
    Column('revision', String(32), nullable=False), Column('sequence', Integer, nullable=False))
turns = Table('org_channel_ai_turn', metadata, *scope(),
    Column('id', String(32), primary_key=True), Column('sequence', Integer, nullable=False),
    Column('actor', String(44), nullable=False), Column('binding', String(64), nullable=False),
    Column('audience', Text, nullable=False), Column('status', String(16), nullable=False),
    Column('model', String(200), nullable=False), Column('model_revision', String(200), nullable=False),
    Column('document', Text, nullable=False), Column('created_at', BigInteger, nullable=False))
executions = Table('org_channel_ai_execution', metadata, *scope(),
    Column('turn_id', String(32), primary_key=True), Column('actor', String(44), nullable=False),
    Column('binding', String(64), nullable=False), Column('plan_digest', String(64), nullable=False),
    Column('state', String(24), nullable=False), Column('task_revision', String(32), nullable=False),
    Column('plan_version', String(32), nullable=False), Column('expires_at', BigInteger, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)

# Separate scope documents; installation remains an explicit operator command.
contexts = Table('org_channel_ai_context', metadata, *scope(),
    Column('revision', String(32), nullable=False), Column('document', Text, nullable=False))

# Per-answer revision dialogue. Never inserted into executable task turns.
reply_revisions = Table('org_channel_ai_reply_revision', metadata, *scope(),
    Column('id', String(32), primary_key=True), Column('target', String(64), nullable=False),
    Column('sequence', Integer, nullable=False), Column('actor', String(44), nullable=False),
    Column('binding', String(64), nullable=False), Column('status', String(16), nullable=False),
    Column('model', String(200), nullable=False), Column('document', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False))

reply_publications = Table('org_channel_ai_reply_publication', metadata, *scope(),
    Column('id', String(32), primary_key=True), Column('target', String(64), nullable=False),
    Column('sequence', Integer, nullable=False), Column('actor', String(44), nullable=False),
    Column('status', String(16), nullable=False), Column('document', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False))
