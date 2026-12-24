# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Organization AI source settings. Saving never contacts a model service."""
import base64
import hmac
import hashlib
import json
import os
import re
import uuid
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, insert, update
from .ai_model_catalog import PublishedModels
from .schema import workspace_ai_settings as settings, workspace_link, workspace_ai_permit, workspace_task_ai_choice as choices, workspace_task_document_choice as document_choices
from .service import OrgError


class WorkspaceAISettings:
    table_map = {}
    def __init__(self, associations, master_key, catalog=None, model_factory=None, platform_factory=None, dialogue_model=None, model_limits=None):
        self.usage = None
        self.weekly_usage = None

        # Operator-chosen limits for own-model dialogue calls only; other features keep the defaults.
        self.dialogue_model = dict(dialogue_model or {})
        # Operator-chosen limits for every own-model call; the dialogue may override them.
        self.model_limits = dict(model_limits or {})
        # How long a call may stay in flight before it is settled as uncertain.
        self.wait_seconds = max(60, self.model_limits.get('deadline', 30) + 30)
        self.catalog = catalog or PublishedModels()
        self.model_factory = model_factory
        self.platform_factory = platform_factory
        if platform_factory is not None: platform_factory.permit_lookup = self._platform_permit
        self.service, self.verifier = associations.service, associations.verifier
        self.service.engine.hide_parameters = True
        if not isinstance(master_key, bytes) or len(master_key) != 32:
            raise ValueError('AI settings require a 32-byte key')
        self.cipher = AESGCM(hmac.new(master_key, b'guduu-organization-ai-settings-v1', hashlib.sha256).digest())

    def metered(self, conn, provider, room, channel, revision, stage, model, *, token, tasks, source=None):
        # Keep task execution limits distinct from weighted weekly accounting.
        if self.weekly_usage:
            provider = self.weekly_usage.wrap(provider, room, task=channel+':'+revision,
                                              purpose=stage, source=source, model=model)
        return self.usage.wrap(conn, provider, room, channel, revision, stage, model, token=token, tasks=tasks) if self.usage else provider

    def _permit_scope(self, request_id):
        return (self.table_map.get(workspace_ai_permit, workspace_ai_permit).c.namespace == self.service.namespace,
                self.table_map.get(workspace_ai_permit, workspace_ai_permit).c.server_name == self.verifier.server_name,
                self.table_map.get(workspace_ai_permit, workspace_ai_permit).c.request_id == request_id)

    def _platform_permit(self, request_id):
        with self.service.engine.connect() as conn:
            document = conn.execute(select(self.table_map.get(workspace_ai_permit, workspace_ai_permit).c.document).where(*self._permit_scope(request_id))).scalar_one_or_none()
            return json.loads(document) if document else None

    def save_platform_permit(self, conn, reference):
        # Caller holds the organization lock after validating the signed lease and task.
        where = self._permit_scope(reference['request_id'])
        values = dict(document=json.dumps(reference))
        if conn.execute(select(self.table_map.get(workspace_ai_permit, workspace_ai_permit).c.request_id).where(*where)).first():
            conn.execute(update(self.table_map.get(workspace_ai_permit, workspace_ai_permit)).where(*where).values(**values))
        else:
            conn.execute(insert(self.table_map.get(workspace_ai_permit, workspace_ai_permit)).values(namespace=self.service.namespace,
                server_name=self.verifier.server_name,request_id=reference['request_id'],**values))

    def _scope(self, table, room):
        return (table.c.namespace == self.service.namespace,
                table.c.server_name == self.verifier.server_name, table.c.room_id == room)

    def _associated(self, conn, room):
        if not conn.execute(select(workspace_link.c.room_id).where(*self._scope(workspace_link, room))).first():
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)

    def _lock(self, conn, room):
        if conn.execute(update(workspace_link).where(*self._scope(workspace_link, room))
                        .values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)

    def _manager(self, token, room):
        actor = self.verifier.verify(token, room)
        if not actor['manager']:
            raise OrgError('FORBIDDEN', 403)
        return actor

    def _public(self, row, catalog=None):
        catalog = catalog if catalog is not None else self.catalog.read()
        if not row:
            return {**catalog, 'revision': '', 'mode': 'disabled', 'endpoint': '', 'model': '', 'has_key': False, 'runtime_status': 'not_connected'}
        ready = (row['mode'] == 'custom' and row['secret'] and self.model_factory and self.model_factory.supports(row['endpoint']))
        if row['mode'] == 'platform':
            ready = (self.platform_factory and catalog['catalog_available'] and
                     re.fullmatch('[a-f0-9]{32}', catalog.get('platform_revision', '')) and
                     any(not row['model'] or m['id'] == row['model'] for m in catalog['platform_models']))
        return {**catalog, **{key: row[key] for key in ('revision', 'mode', 'endpoint', 'model')},
                'has_key': bool(row['secret']), 'runtime_status': 'planning_available' if ready else 'not_connected'}

    def read(self, token, room):
        before = self._manager(token, room)
        with self.service.engine.connect() as conn:
            self._associated(conn, room)
            row = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
            if self._manager(token, room) != before:
                raise OrgError('AI_SETTINGS_CHANGED', 409)
            return self._public(row)

    def save(self, token, room, revision, mode, endpoint, model, api_key):
        if (not isinstance(revision, str) or not re.fullmatch('(?:[a-f0-9]{32})?', revision) or
                not isinstance(mode, str) or mode not in {'disabled', 'platform', 'custom'} or
                any(not isinstance(value, str) for value in (endpoint, model, api_key)) or
                len(endpoint) > 2048 or len(model) > 200 or len(api_key) > 8192 or
                any(re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', value) for value in (endpoint, model, api_key))):
            raise OrgError('AI_SETTINGS_INVALID', 400)
        if (mode == 'disabled' and any((endpoint, model, api_key))) or (mode == 'platform' and any((endpoint, api_key))):
            raise OrgError('AI_SETTINGS_INVALID', 400)
        if mode == 'custom':
            try:
                url = urlsplit(endpoint)
                if (url.scheme != 'https' or not url.hostname or url.username is not None or
                        url.password is not None or url.query or url.fragment or not model.strip() or
                        endpoint != endpoint.strip() or any(c.isspace() for c in endpoint)):
                    raise ValueError()
                _ = url.port  # Accessing .port validates it: an invalid port raises ValueError here.
            except ValueError:
                raise OrgError('AI_SETTINGS_INVALID', 400) from None
        before = self._manager(token, room)
        catalog = self.catalog.read()
        if mode == 'platform' and (not catalog['catalog_available'] or (model and not any(m['id'] == model for m in catalog['platform_models']))):
            raise OrgError('AI_SETTINGS_MODEL_UNAVAILABLE', 409)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            if self._manager(token, room) != before:
                raise OrgError('AI_SETTINGS_CHANGED', 409)
            old = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
            if revision != (old['revision'] if old else ''):
                raise OrgError('AI_SETTINGS_CHANGED', 409)
            secret = ''
            if mode == 'custom':
                if api_key:
                    nonce = os.urandom(12)
                    aad = json.dumps([self.service.namespace, self.verifier.server_name, room, endpoint]).encode()
                    secret = base64.b64encode(nonce + self.cipher.encrypt(nonce, api_key.encode(), aad)).decode()
                elif old and old['mode'] == 'custom' and old['endpoint'] == endpoint and old['secret']:
                    secret = old['secret']
                else:
                    raise OrgError('AI_SETTINGS_KEY_REQUIRED', 400)
            values = dict(revision=uuid.uuid4().hex, mode=mode, endpoint=endpoint, model=model,
                          secret=secret, updated_at=int(self.service.clock()))
            if old:
                conn.execute(update(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room)).values(**values))
            else:
                conn.execute(insert(self.table_map.get(settings, settings)).values(namespace=self.service.namespace,
                    server_name=self.verifier.server_name, room_id=room, **values))
            if self._manager(token, room) != before:
                raise OrgError('AI_SETTINGS_CHANGED', 409)
            return self._public(values, catalog)

    def planning_options(self, conn, room):
        row = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
        if not row or row['mode'] == 'disabled':
            return []
        if row['mode'] == 'custom':
            return [{'id': row['model'], 'name': row['model']}]
        catalog = self.catalog.read()
        if not catalog['catalog_available']:
            return []
        # Older organization selections remain restrictive until explicitly resaved.
        return [m for m in catalog['platform_models'] if (not row['model'] or m['id'] == row['model'])
                and m.get('planning_available', True)]

    def planning_choice(self, conn, room, context):
        return conn.execute(select(self.table_map.get(choices, choices)).where(*self._scope(self.table_map.get(choices, choices), room),
            self.table_map.get(choices, choices).c.channel == context['channel'], self.table_map.get(choices, choices).c.revision == context['revision'])).mappings().first()

    def document_choice(self, conn, room, context):
        return conn.execute(select(self.table_map.get(document_choices, document_choices)).where(*self._scope(self.table_map.get(document_choices, document_choices), room),
            self.table_map.get(document_choices, document_choices).c.channel == context['channel'], self.table_map.get(document_choices, document_choices).c.revision == context['revision'])).mappings().first()

    def _selected_row(self, conn, room, context, stage='planning'):
        row = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
        if not row or not context:
            return row
        document_choice = self.document_choice(conn, room, context) if stage == 'document' else None
        # Preserve existing tasks until the owner explicitly configures this stage.
        choice = document_choice or self.planning_choice(conn, room, context)
        options = self.planning_options(conn, room)
        if not options:
            raise OrgError('TASK_AI_UNAVAILABLE', 503)
        if choice and choice['mode'] == 'manual':
            model = choice['model']
            if not any(m['id'] == model for m in options):
                raise OrgError('TASK_AI_UNAVAILABLE', 503)
        else:
            # Stable allocation, independent of catalog ordering; no calls or retries.
            options = sorted(options, key=lambda m: m['id'])
            seed = json.dumps([self.service.namespace, room, context['channel'], context['revision'], 'document' if document_choice else 'planning'])
            model = options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]['id']
        revision = row['revision']
        if choice or model != row['model']:
            revision = hashlib.sha256(json.dumps([revision, choice['choice_revision'] if choice else '', model]).encode()).hexdigest()[:32]
        return {**row, 'model': model, 'revision': revision}

    def planning_config_revision(self, conn, room):
        return conn.execute(select(self.table_map.get(settings, settings).c.revision).where(*self._scope(self.table_map.get(settings, settings), room))).scalar_one_or_none()

    def planning_permit_intent(self, conn, room, context):
        """Caller verifies owner and task before and after this catalog lookup."""
        row = self._selected_row(conn, room, context)
        if not row or row['mode'] != 'platform' or not self.platform_factory:
            raise OrgError('TASK_AI_UNAVAILABLE', 503)
        try:
            catalog = self.catalog.read()
            if not catalog['catalog_available'] or not any(m['id'] == row['model'] for m in catalog['platform_models']):
                raise ValueError()
            return self.platform_factory.permit_intent(self.service.namespace, self.verifier.server_name, room,
                context['channel'], context['revision'], row['model'], catalog.get('platform_revision', ''),
                context['goal'], context['acceptance'])
        except Exception:
            raise OrgError('TASK_AI_UNAVAILABLE', 503) from None

    def planning_selection(self, conn, room, context=None):
        """Internal only: caller must hold the organization lock and verify task authority."""
        row = self._selected_row(conn, room, context)
        if row and row['mode'] == 'platform' and self.platform_factory and context:
            try:
                catalog = self.catalog.read()
                if not catalog['catalog_available'] or not any(m['id'] == row['model'] for m in catalog['platform_models']):
                    raise ValueError()
                provider = self.platform_factory.prepare(self.service.namespace, self.verifier.server_name, room,
                    context['channel'], context['revision'], row['model'], catalog.get('platform_revision', ''),
                    context['goal'], context['acceptance'])
                revision = hashlib.sha256((row['revision'] + provider.confirmation).encode()).hexdigest()[:32]
                return {**row, 'revision': revision, '_platform_provider': provider, '_available': provider.available}
            except Exception:
                raise OrgError('TASK_AI_UNAVAILABLE', 503) from None
        if not row or row['mode'] != 'custom' or not row['secret'] or not self.model_factory or not self.model_factory.supports(row['endpoint']):
            raise OrgError('TASK_AI_UNAVAILABLE', 503)
        return row

    def planning_provider(self, row, room, **limits):
        if row['mode'] == 'platform':
            if '_platform_provider' not in row:
                raise OrgError('TASK_AI_UNAVAILABLE', 503)
            return row['_platform_provider']
        try:
            packed = base64.b64decode(row['secret'], validate=True)
            aad = json.dumps([self.service.namespace, self.verifier.server_name, room, row['endpoint']]).encode()
            key = self.cipher.decrypt(packed[:12], packed[12:], aad).decode()
            return self.model_factory(row['endpoint'], row['model'], key, **(limits or self.model_limits))
        except Exception:
            raise OrgError('TASK_AI_UNAVAILABLE', 503) from None

    def document_selection(self, conn, room, context):
        """Separate capability: planning grants never authorize document generation."""
        row = self._selected_row(conn, room, context, stage='document')
        if row and row['mode']=='platform' and self.platform_factory and self.platform_factory.documents_enabled:
            catalog=self.catalog.read()
            if not catalog['catalog_available'] or not any(m['id']==row['model'] for m in catalog['platform_models']):
                raise OrgError('TASK_RUN_UNAVAILABLE',503)
            revision=hashlib.sha256((row['revision']+catalog['platform_revision']).encode()).hexdigest()[:32]
            return {**row,'revision':revision,'_catalog_revision':catalog['platform_revision']}
        if not row or row['mode'] != 'custom':raise OrgError('TASK_RUN_UNAVAILABLE',503)
        if not row['secret'] or not self.model_factory or not self.model_factory.supports(row['endpoint']):
            raise OrgError('TASK_RUN_UNAVAILABLE',503)
        return row

    def document_provider(self, row, room, context):
        if row['mode']=='platform':
            if not self.platform_factory or not self.platform_factory.documents_enabled:raise OrgError('TASK_RUN_UNAVAILABLE',503)
            return self.platform_factory.document(self.service.namespace,self.verifier.server_name,room,
                context['channel'],context['revision'],context['plan_version'],context['step_index'],
                row['model'],row['_catalog_revision'])
        return self.planning_provider(row,room)

    def review_selection(self, conn, room, context, mode, model):
        """Independent advisory stage; no planning/document capability fallback."""
        if mode not in ('auto', 'manual') or type(model) is not str or (mode == 'auto' and model):
            raise OrgError('INVALID_REQUEST')
        row = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
        if not row or row['mode'] == 'disabled':
            raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
        options = self.planning_options(conn, room)
        if not options or (mode == 'manual' and not any(m['id'] == model for m in options)):
            raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
        if mode == 'auto':
            options = sorted(options, key=lambda m: m['id'])
            seed = json.dumps([self.service.namespace, room, context['channel'], context['revision'], 'review'])
            model = options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]['id']
        catalog_revision = ''
        if row['mode'] == 'platform':
            if not self.platform_factory or not getattr(self.platform_factory, 'reviews_enabled', False):
                raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
            catalog = self.catalog.read()
            if not catalog['catalog_available'] or not any(m['id'] == model for m in catalog['platform_models']):
                raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
            catalog_revision = catalog['platform_revision']
        elif (row['mode'] != 'custom' or not row['secret'] or not self.model_factory or
                not self.model_factory.supports(row['endpoint'])):
            raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
        revision = hashlib.sha256(json.dumps([row['revision'], catalog_revision, mode, model, 'review']).encode()).hexdigest()[:32]
        return {**row, 'model': model, 'revision': revision, '_catalog_revision': catalog_revision}

    def review_provider(self, row, room, context):
        if row['mode'] == 'platform':
            if not self.platform_factory or not getattr(self.platform_factory, 'reviews_enabled', False):
                raise OrgError('TASK_REVIEW_UNAVAILABLE', 503)
            return self.platform_factory.review(self.service.namespace, self.verifier.server_name, room,
                context['channel'], context['revision'], context['input_digest'],
                row['model'], row['_catalog_revision'])
        # Only the custom credential/model adapter is shared, never a platform permit.
        return self.planning_provider(row, room)

    def code_selection(self, conn, room, context, mode, model):
        """Independent advisory stage; no planning/document capability fallback."""
        if mode not in ('auto', 'manual') or type(model) is not str or (mode == 'auto' and model):
            raise OrgError('INVALID_REQUEST')
        row = conn.execute(select(self.table_map.get(settings, settings)).where(*self._scope(self.table_map.get(settings, settings), room))).mappings().first()
        if not row or row['mode'] == 'disabled':
            raise OrgError('TASK_CODE_UNAVAILABLE', 503)
        options = self.planning_options(conn, room)
        if not options or (mode == 'manual' and not any(m['id'] == model for m in options)):
            raise OrgError('TASK_CODE_UNAVAILABLE', 503)
        if mode == 'auto':
            options = sorted(options, key=lambda m: m['id'])
            seed = json.dumps([self.service.namespace, room, context['channel'], context['revision'], 'code'])
            model = options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]['id']
        catalog_revision = ''
        if row['mode'] == 'platform':
            if not self.platform_factory or not getattr(self.platform_factory, 'code_enabled', False):
                raise OrgError('TASK_CODE_UNAVAILABLE', 503)
            catalog = self.catalog.read()
            if not catalog['catalog_available'] or not any(m['id'] == model for m in catalog['platform_models']):
                raise OrgError('TASK_CODE_UNAVAILABLE', 503)
            catalog_revision = catalog['platform_revision']
        elif (row['mode'] != 'custom' or not row['secret'] or not self.model_factory or
                not self.model_factory.supports(row['endpoint'])):
            raise OrgError('TASK_CODE_UNAVAILABLE', 503)
        revision = hashlib.sha256(json.dumps([row['revision'], catalog_revision, mode, model, 'code']).encode()).hexdigest()[:32]
        return {**row, 'model': model, 'revision': revision, '_catalog_revision': catalog_revision}

    def code_provider(self, row, room, context):
        if row['mode'] == 'platform':
            if not self.platform_factory or not getattr(self.platform_factory, 'code_enabled', False):
                raise OrgError('TASK_CODE_UNAVAILABLE', 503)
            return self.platform_factory.code(self.service.namespace, self.verifier.server_name, room,
                context['channel'], context['revision'], context['input_digest'],
                row['model'], row['_catalog_revision'])
        # Only the custom credential/model adapter is shared, never a platform permit.
        return self.planning_provider(row, room)

    def dialogue_options(self, conn, room):
        from .schema import workspace_ai_settings
        row = conn.execute(select(self.table_map.get(workspace_ai_settings, workspace_ai_settings)).where(*self._scope(self.table_map.get(workspace_ai_settings, workspace_ai_settings), room))).mappings().first()
        if not row or row['mode'] == 'disabled': return []
        if row['mode'] == 'custom':
            return [{'id': row['model'], 'name': row['model']}] if row['secret'] and self.model_factory and self.model_factory.supports(row['endpoint']) else []
        if not self.platform_factory or not getattr(self.platform_factory, 'dialogue_enabled', False): return []
        return self.planning_options(conn, room)

    def dialogue_selection(self, conn, room, model):
        from .schema import workspace_ai_settings
        if not any(m['id'] == model for m in self.dialogue_options(conn, room)):
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        row = dict(conn.execute(select(self.table_map.get(workspace_ai_settings, workspace_ai_settings)).where(*self._scope(self.table_map.get(workspace_ai_settings, workspace_ai_settings), room))).mappings().one())
        row['model'] = model
        if row['mode'] == 'platform':
            row['catalog_revision'] = self.catalog.read()['platform_revision']
            row['revision'] += ':' + row['catalog_revision']
        return row

    def dialogue_provider(self, row, room, context):
        if row['mode'] == 'platform':
            from guduu_edition_global.platform_dialogue import PlatformDialogue
            if not self.platform_factory or not getattr(self.platform_factory, 'dialogue_enabled', False):
                raise OrgError('DIALOGUE_UNAVAILABLE', 503)
            return PlatformDialogue(self.platform_factory, self.service.namespace, self.verifier.server_name,
                room, context['channel'], context['revision'], context['input_digest'], row['model'], row['catalog_revision'])
        return self.planning_provider(row, room, **{**self.model_limits, **self.dialogue_model})
