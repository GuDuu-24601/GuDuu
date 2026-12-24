# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Personal task storage for shared engines; no organization association rows."""
from sqlalchemy import MetaData, Table, Column, String, ForeignKeyConstraint
from . import schema as original
from . import task_usage_schema as usage

metadata = MetaData()
containers = Table('org_personal_ai_scope', metadata,
    Column('namespace', String(128), primary_key=True),
    Column('server_name', String(255), primary_key=True),
    Column('room_id', String(255), primary_key=True))
names = ('workspace_channel_task', 'workspace_task_event', 'workspace_task_plan',
         'workspace_task_ai_choice', 'workspace_task_document_choice', 'workspace_task_run',
         'workspace_task_review', 'workspace_task_notification', 'workspace_ai_settings',
         'workspace_ai_permit')
sources = [*(getattr(original, n) for n in names), *usage.metadata.sorted_tables]
renamed = {table.name: 'personal_' + table.name for table in sources}
renamed['org_workspace_link'] = containers.name
table_map = {}
for table in sources:
    constraints = [ForeignKeyConstraint([e.parent.name for e in fk.elements],
        [renamed[e.column.table.name] + '.' + e.column.name for e in fk.elements])
        for fk in table.foreign_key_constraints]
    table_map[table] = Table(renamed[table.name], metadata,
        *(Column(c.name, c.type, primary_key=c.primary_key, nullable=c.nullable) for c in table.columns),
        *constraints)


def install_schema(engine):
    metadata.create_all(engine)
