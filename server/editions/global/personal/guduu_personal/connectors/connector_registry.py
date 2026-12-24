# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared read service contracts. Capabilities describe routes, not grants."""
from dataclasses import dataclass

from guduu_personal.catalog import launch_policy


@dataclass(frozen=True)
class Service:
    provider: str
    scope: str
    authorize: str
    reads: str
    detail: bool = False
    search: bool = False

    def projection(self, value):
        return {**value, 'readable': bool(value.get(self.scope))}


SERVICES = {
    'gmail': Service('google','gmail_readable','google_gmail_start','Inbox metadata',True,True),
    'youtube': Service('google','youtube_readable','google_start','Subscriptions and recent videos'),
    'x': Service('x','timeline_readable','x_start','Timeline'),
    'notion': Service('notion','readable','notion_start','Shared pages',True,True),
    'dropbox': Service('dropbox','readable','dropbox_start','Folder metadata only',True),
    'slack': Service('slack','readable','slack_start','Joined conversations',True),
    'calendar': Service('google','calendar_readable','google_calendar_start','Calendars and events'),
    'drive': Service('google','drive_readable','google_drive_start','Files visible to this grant'),
}


def card(service, projected):
    spec = SERVICES[service]
    if (projected['readable'] or not launch_policy.service_allowed(service)
            or not launch_policy.allowed('actions', spec.authorize)):
        return None
    status = projected.get('status')
    return dict(service=service, provider=spec.provider, action=spec.authorize,
                available=bool(projected.get('configured')),
                status='permission_required' if status == 'connected' else status)
