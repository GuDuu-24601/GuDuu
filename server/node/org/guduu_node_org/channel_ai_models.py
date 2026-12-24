# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Channel-scoped model selection, with an explicit host default and org override."""
import copy
import hashlib
import json
from sqlalchemy import select
from guduu_contracts.ai_dialogue import validate_input, input_digest
from guduu_editions.interfaces import Message, TurnResult
from .workspace_ai_settings import WorkspaceAISettings
from .schema import workspace_ai_settings
from .personal_ai_schema import table_map as personal_tables
from .service import OrgError


class ChannelTaskSettings(WorkspaceAISettings):
    def __init__(self, settings, *, default_model, allowed_rooms, personal=False, custom_entitlement=None, personal_channels=False):
        self.__dict__.update(settings.__dict__)
        self.default_model = default_model
        self.allowed_rooms = frozenset(allowed_rooms)
        # Host opt-in only; the personal runner still revalidates actual personal
        # room creation, membership and owner authority for every operation.
        if type(personal_channels) is not bool or personal_channels and not personal:
            raise ValueError('Dynamic channel admission is personal-only')
        self.personal_channels = personal_channels
        # Trusted billing integration only. Browser claims never enable custom keys.
        self.custom_entitlement = custom_entitlement
        self.table_map = personal_tables if personal else settings.table_map
        self.usage = None if personal else settings.usage
        self.weekly_usage = None if personal else settings.weekly_usage
        if self.platform_factory:
            self.platform_factory = copy.copy(self.platform_factory)
            self.platform_factory.permit_lookup = self._platform_permit

    def _row_or_default(self, conn, room):
        if room not in self.allowed_rooms and not self.personal_channels:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        table = self.table_map.get(workspace_ai_settings, workspace_ai_settings)
        row = conn.execute(select(table).where(*self._scope(table, room))).mappings().first()
        # Explicit disabled settings are authoritative. Defaults only fill absence.
        if row and (row['mode'] != 'custom' or self.custom_entitlement and self.custom_entitlement(room)):
            return row
        if not self.default_model or not self.platform_factory:
            return None
        return dict(mode='platform', model=self.default_model, endpoint='', secret='',
            revision=hashlib.sha256(('channel-ai-default-v1:' + self.default_model).encode()).hexdigest()[:32])

    def planning_options(self, conn, room):
        row = self._row_or_default(conn, room)
        if not row or row['mode'] == 'disabled':
            return []
        if row['mode'] == 'custom':
            return [dict(id=row['model'], name=row['model'])] if row['secret'] and self.model_factory and self.model_factory.supports(row['endpoint']) else []
        catalog = self.catalog.read()
        return [m for m in catalog['platform_models'] if catalog['catalog_available']
                and (not row['model'] or m['id'] == row['model']) and m.get('planning_available', True)]

    def _selected_row(self, conn, room, context, stage='planning'):
        table = self.table_map.get(workspace_ai_settings, workspace_ai_settings)
        stored = conn.execute(select(table).where(*self._scope(table, room))).mappings().first()
        if stored and (stored['mode'] != 'custom' or self.custom_entitlement and self.custom_entitlement(room)):
            return super()._selected_row(conn, room, context, stage)
        return self._row_or_default(conn, room)


class ChannelModels:
    def __init__(self, organization, personal):
        self.organization, self.personal = organization, personal

    def settings(self, room, channel):
        return self.personal if room == channel else self.organization

    def options(self, conn, room, channel, snapshot):
        settings = self.settings(room, channel)
        options = settings.planning_options(conn, room)
        row = settings._row_or_default(conn, room)
        if row and row['mode'] == 'platform' and not getattr(settings.platform_factory, 'dialogue_enabled', False):
            return []
        return options

    def select(self, conn, room, channel, snapshot, model):
        settings = self.settings(room, channel)
        if not any(m['id'] == model for m in self.options(conn, room, channel, snapshot)):
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        row = dict(settings._row_or_default(conn, room), model=model)
        if row['mode'] == 'platform':
            row['catalog_revision'] = settings.catalog.read()['platform_revision']
            row['revision'] += ':' + row['catalog_revision']
        return row

    def provider(self, selected, room, channel, identity):
        settings = self.settings(room, channel)
        if selected['mode'] != 'platform':
            return settings.planning_provider(selected, room)
        from guduu_edition_global.platform_dialogue import PlatformDialogue
        class SharedProvider:
            reported_usage = None
            def complete_with_tools(self, messages, tools):
                if tools:
                    raise OrgError('INVALID_REQUEST')
                source = validate_input(dict(version=2, turn_id=identity,
                    messages=[dict(role=m.role, content=m.content) for m in messages[1:]]))
                digest = input_digest(source)
                # Distinct namespace prevents private/shared request ID collisions.
                provider = PlatformDialogue(settings.platform_factory,
                    'channel-ai:' + settings.service.namespace, settings.verifier.server_name,
                    room, channel, identity, digest, selected['model'], selected['catalog_revision'])
                try:
                    output = provider.complete_with_tools([Message('system', ''), Message('user',
                        json.dumps(dict(input_digest=digest, dialogue=source), ensure_ascii=False))], [])
                finally:
                    self.reported_usage = getattr(provider, 'reported_usage', None)
                result = json.loads(output.text)
                return TurnResult(text=json.dumps({k: result[k] for k in ('reply', 'plan')}, ensure_ascii=False))
        return SharedProvider()
