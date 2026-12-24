# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit task call budgets and metadata-only usage journal."""
from sqlalchemy import MetaData,Table,Column,String,BigInteger,Text
metadata=MetaData()
def scope():return [Column(k,String(n),primary_key=True) for k,n in [('namespace',128),('server_name',255),('room_id',255),('channel',255)]]
budgets=Table('org_task_budget',metadata,*scope(),Column('version',String(32),nullable=False),Column('owner',String(44),nullable=False),Column('binding',String(64),nullable=False),Column('max_calls',BigInteger,nullable=False),Column('updated_at',BigInteger,nullable=False))
calls=Table('org_task_usage',metadata,*scope(),Column('id',String(32),primary_key=True),Column('source_channel',String(255),nullable=False),Column('revision',String(32),nullable=False),Column('stage',String(16),nullable=False),Column('model',String(200),nullable=False),Column('status',String(16),nullable=False),Column('usage',Text,nullable=False),Column('created_at',BigInteger,nullable=False),Column('updated_at',BigInteger,nullable=False))
def install_schema(engine):metadata.create_all(engine)
