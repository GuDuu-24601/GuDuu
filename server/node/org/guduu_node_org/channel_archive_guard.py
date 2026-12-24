# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Serialize lifecycle actions against unresolved channel permission writes."""
from sqlalchemy import select
from .schema import workspace_channel_archive as archives, workspace_department_sync as department_sync, department_automation_job as jobs, department_robot_enrollment as enrollments
from .service import OrgError


def guard_archive(conn, namespace, server, room, *, ignore_department=False, ignore_automation=False, ignore_enrollment=False):
    if not ignore_enrollment and conn.execute(select(enrollments.c.id).where(
            enrollments.c.namespace == namespace, enrollments.c.server_name == server,
            enrollments.c.room_id == room, enrollments.c.status == 'uncertain')).first():
        raise OrgError('ROBOT_ENROLLMENT_PENDING', 409)
    if not ignore_automation and conn.execute(select(jobs.c.id).where(
            jobs.c.namespace == namespace, jobs.c.server_name == server,
            jobs.c.room_id == room, jobs.c.status == 'uncertain')).first():
        raise OrgError('AUTOMATION_PENDING', 409)
    if not ignore_department and conn.execute(select(department_sync.c.id).where(
            department_sync.c.namespace == namespace, department_sync.c.server_name == server,
            department_sync.c.room_id == room, department_sync.c.status.in_(['ready', 'uncertain']))).first():
        raise OrgError('DEPARTMENT_SYNC_PENDING', 409)
    if conn.execute(select(archives.c.id).where(archives.c.namespace == namespace,
            archives.c.server_name == server, archives.c.room_id == room,
            archives.c.status.in_(['archive_uncertain', 'restore_uncertain']))).first():
        raise OrgError('ARCHIVE_PENDING', 409)
