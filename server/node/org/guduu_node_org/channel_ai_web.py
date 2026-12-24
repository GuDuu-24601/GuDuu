# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Same-origin explicit channel conversation requests; GET never calls AI."""
import re
from flask import Blueprint, Response, jsonify, request
from .service import OrgError
from .workspace_task_review import _decode
from . import budget_confirmation_audit


def blueprint(service, origins):
    bp = Blueprint('channel_ai', __name__)

    @bp.record_once
    def register_agent_host(state):
        state.app.extensions['guduu_channel_ai'] = service

    @bp.after_request
    def private(response):
        budget_confirmation_audit.finish(response.status_code)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Vary'] = 'Authorization'
        return response

    @bp.errorhandler(OrgError)
    def error(exc):
        return jsonify(error=exc.code), exc.status

    @bp.route('/organizations/api/v1/workspace/channel-ai', methods=['GET', 'POST'])
    def conversation():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        token = auth[7:]
        if request.method == 'GET':
            keys = set(request.args)
            cursor_keys = {'after_task', 'after_sequence'}
            base_keys = keys - cursor_keys
            if (base_keys not in ({'room_id', 'channel'}, {'room_id', 'channel', 'source_turn'}) or
                    (keys & cursor_keys) not in (set(), cursor_keys) or
                    any(len(request.args.getlist(k)) != 1 for k in request.args)):
                raise OrgError('INVALID_REQUEST')
            if 'source_turn' in request.args and not re.fullmatch('[a-f0-9]{32}',request.args['source_turn']):raise OrgError('INVALID_REQUEST')
            task = request.args.get('after_task')
            sequence = request.args.get('after_sequence')
            if task is not None and (not re.fullmatch('[a-f0-9]{32}', task) or
                    not re.fullmatch(r'0|[1-9][0-9]{0,14}', sequence or '')):
                raise OrgError('INVALID_REQUEST')
            from .task_state_events import since
            result = service.read(token, request.args['room_id'], request.args['channel'], request.args.get('source_turn'))
            return jsonify(since(result, task, int(sequence) if sequence is not None else None))
        if request.headers.get('Origin') not in origins or not request.is_json:
            raise OrgError('FORBIDDEN', 403)
        if request.args or request.content_length is None or request.content_length > 24000:
            raise OrgError('INVALID_REQUEST')
        try:
            data = _decode(request.get_data(as_text=True))
        except Exception:
            raise OrgError('INVALID_REQUEST') from None
        if type(data) is not dict or data.get('consent') is not True:
            raise OrgError('INVALID_REQUEST')
        common = {'room_id', 'channel', 'action', 'consent'}
        if data.get('action') == 'detach_artifact' and set(data) == common | {'turn_id','plan_digest','artifact_id'}:
            if data['room_id'] != data['channel'] or not service.agent:raise OrgError('FORBIDDEN',403)
            from .channel_ai_artifact_inputs import detach
            detach(service.agent,token,data['room_id'],data['turn_id'],data['plan_digest'],data['artifact_id'])
            return jsonify(service.read(token,data['room_id'],data['channel']))
        if data.get('action') == 'attach_artifact' and set(data) == common | {'turn_id','plan_digest','reference'}:
            if data['room_id'] != data['channel'] or not service.agent:raise OrgError('FORBIDDEN',403)
            from .channel_ai_artifact_inputs import attach
            attach(service.agent,token,data['room_id'],data['turn_id'],data['plan_digest'],data['reference'])
            return jsonify(service.read(token,data['room_id'],data['channel']))
        if data.get('action') == 'recover_result' and set(data) == common | {'event'}:
            from .channel_ai_natural import NaturalTasks
            return jsonify(NaturalTasks(service).send(token, data['room_id'], data['channel'], data['event'], cached_only=True))
        if data.get('action') == 'natural' and set(data) == common | {'event'}:
            from .channel_ai_natural import NaturalTasks
            return jsonify(NaturalTasks(service).send(token, data['room_id'], data['channel'], data['event']))
        if data.get('action') == 'send' and set(data) == common | {'revision', 'id', 'text', 'model'}:
            return jsonify(service.send(token, data['room_id'], data['channel'], data['revision'],
                                        data['id'], data['text'], data['model']))
        if data.get('action') == 'confirm' and set(data) == common | {'turn_id', 'plan_digest', 'reviewer'}:
            return jsonify(service.confirm(token, data['room_id'], data['channel'], data['turn_id'], data['plan_digest'], data['reviewer']))
        if data.get('action') == 'natural_advance' and set(data) == common | {'turn_id','request_id'}:
            if data['room_id'] != data['channel']:raise OrgError('FORBIDDEN', 403)
            service.execution.advance(token, data['room_id'], data['channel'], data['turn_id'], authorization_turn=data['request_id'])
            return jsonify(service.read(token, data['room_id'], data['channel']))
        if data.get('action') in ('task_budget_confirm','task_budget_refresh','task_budget_cancel'):
            confirm=data['action']=='task_budget_confirm'
            expected=common|{'turn_id','task_revision'}|({'quote_id','quote_revision'} if confirm else set())
            if set(data)!=expected or data['room_id']!=data['channel']:raise OrgError('INVALID_REQUEST')
            if confirm:budget_confirmation_audit.begin(data['action'],data['quote_id'])
            from .channel_ai_natural import NaturalTasks
            return jsonify(NaturalTasks(service).budget(token,data['room_id'],data['turn_id'],data['task_revision'],
                data['action'].removeprefix('task_budget_'),data.get('quote_id'),data.get('quote_revision')))
        if data.get('action') in ('agent_budget_confirm','agent_budget_refresh'):
            confirm=data['action']=='agent_budget_confirm'
            expected=common|{'turn_id','task_revision'}|({'quote_id','quote_revision'} if confirm else set())
            if set(data)!=expected or data['room_id']!=data['channel'] or not service.agent:raise OrgError('INVALID_REQUEST')
            if confirm:budget_confirmation_audit.begin(data['action'],data['quote_id'])
            service.agent.budget(token,data['room_id'],data['turn_id'],data['task_revision'],
                'confirm' if confirm else 'refresh',data.get('quote_id'),data.get('quote_revision'))
            return jsonify(service.read(token,data['room_id'],data['channel']))
        if data.get('action') == 'stop' and set(data) == common | {'turn_id'}:
            if data['room_id'] != data['channel']:raise OrgError('FORBIDDEN', 403)
            if not service.agent or not service.agent.control(token,data['room_id'],data['turn_id'],'stop'):
                service.execution.stop(token, data['room_id'], data['channel'], data['turn_id'])
            return jsonify(service.read(token, data['room_id'], data['channel']))
        if data.get('action') == 'advance' and set(data) == common | {'turn_id'}:
            return jsonify(service.advance(token, data['room_id'], data['channel'], data['turn_id']))
        if data.get('action') == 'accept' and set(data) == common | {'turn_id', 'task_revision'}:
            return jsonify(service.accept(token, data['room_id'], data['channel'], data['turn_id'], data['task_revision']))
        raise OrgError('INVALID_REQUEST')
    @bp.route('/organizations/api/v1/workspace/task-inbox', methods=['GET', 'POST'])
    def task_inbox():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None or not service.agent or not getattr(service, 'task_inbox_available', False):
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        from .task_inbox import TaskInbox
        queue = TaskInbox(service)
        if request.method == 'GET':
            if set(request.args) != {'room_id'} or len(request.args.getlist('room_id')) != 1:
                raise OrgError('INVALID_REQUEST')
            return jsonify(queue.read(auth[7:], request.args['room_id']))
        if request.headers.get('Origin') not in origins or not request.is_json:
            raise OrgError('FORBIDDEN', 403)
        if request.args or request.content_length is None or request.content_length > 24000:
            raise OrgError('INVALID_REQUEST')
        try:
            data = _decode(request.get_data(as_text=True))
        except Exception:
            raise OrgError('INVALID_REQUEST') from None
        if type(data) is not dict or data.get('consent') is not True:
            raise OrgError('INVALID_REQUEST')
        expected = {'room_id', 'action', 'id', 'consent'}
        if data.get('action') == 'add':
            expected |= {'task', 'text'}
        if set(data) != expected:
            raise OrgError('INVALID_REQUEST')
        return jsonify(queue.change(auth[7:], data['room_id'], data['action'], data['id'], data.get('task'), data.get('text')))

    @bp.route('/organizations/api/v1/workspace/reply-revisions', methods=['GET', 'POST'])
    def reply_revisions():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        from .channel_ai_reply_revision import ReplyRevisions
        revisions = ReplyRevisions(service.conversation)
        common = {'room_id', 'channel', 'kind', 'event'}
        if request.method == 'GET':
            if set(request.args) != common or any(len(request.args.getlist(k)) != 1 for k in request.args):
                raise OrgError('INVALID_REQUEST')
            return jsonify(revisions.read(auth[7:], request.args['room_id'], request.args['channel'], request.args['kind'], request.args['event']))
        if request.headers.get('Origin') not in origins or not request.is_json:
            raise OrgError('FORBIDDEN', 403)
        if request.args or request.content_length is None or request.content_length > 24000:
            raise OrgError('INVALID_REQUEST')
        try:
            data = _decode(request.get_data(as_text=True))
        except Exception:
            raise OrgError('INVALID_REQUEST') from None
        if type(data) is dict and set(data) == common | {'consent', 'action', 'proposal', 'revision', 'source_digest', 'base_version', 'native_version'} and data['consent'] is True and data['action'] == 'apply':
            from .channel_ai_reply_publish import ReplyPublications
            ReplyPublications(revisions).apply(auth[7:], data['room_id'], data['channel'], data['kind'], data['event'],
                data['proposal'], data['revision'], data['source_digest'], data['base_version'], data['native_version'])
            return jsonify(revisions.read(auth[7:], data['room_id'], data['channel'], data['kind'], data['event']))
        if type(data) is not dict or set(data) != common | {'consent', 'id', 'revision', 'source_digest', 'text', 'model'} or data['consent'] is not True:
            raise OrgError('INVALID_REQUEST')
        return jsonify(revisions.send(auth[7:], data['room_id'], data['channel'], data['kind'], data['event'],
            data['id'], data['revision'], data['source_digest'], data['text'], data['model']))

    @bp.route('/organizations/api/v1/workspace/ai-context', methods=['GET', 'POST'])
    def context():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        context_service = service.conversation.context
        if request.method == 'GET':
            if set(request.args) != {'room_id', 'channel', 'level'} or any(len(request.args.getlist(k)) != 1 for k in request.args):
                raise OrgError('INVALID_REQUEST')
            return jsonify(context_service.read(auth[7:], request.args['room_id'], request.args['channel'], request.args['level']))
        if request.headers.get('Origin') not in origins or not request.is_json:
            raise OrgError('FORBIDDEN', 403)
        if request.args or request.content_length is None or request.content_length > 120000:
            raise OrgError('INVALID_REQUEST')
        try:
            data = _decode(request.get_data(as_text=True))
        except Exception:
            raise OrgError('INVALID_REQUEST') from None
        if type(data) is not dict or set(data) != {'room_id', 'channel', 'level', 'revision', 'data', 'action'}:
            raise OrgError('INVALID_REQUEST')
        return jsonify(context_service.save(auth[7:], data['room_id'], data['channel'], data['level'], data['revision'], data['data'], data['action']))
    @bp.route('/organizations/api/v1/workspace/space-resources', methods=['GET', 'POST'])
    def space_resources():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        resources = service.conversation.context.resources
        if request.method == 'GET':
            if set(request.args) != {'room_id', 'channel', 'kind'} or any(len(request.args.getlist(k)) != 1 for k in request.args):
                raise OrgError('INVALID_REQUEST')
            return jsonify(resources.read(auth[7:], request.args['room_id'], request.args['channel'], request.args['kind']))
        if request.headers.get('Origin') not in origins or not request.is_json:
            raise OrgError('FORBIDDEN', 403)
        if request.args or request.content_length is None or request.content_length > 32000:
            raise OrgError('INVALID_REQUEST')
        try:
            data = _decode(request.get_data(as_text=True))
        except Exception:
            raise OrgError('INVALID_REQUEST') from None
        if type(data) is not dict or set(data) != {'room_id', 'channel', 'kind', 'revision', 'action', 'data'}:
            raise OrgError('INVALID_REQUEST')
        return jsonify(resources.mutate(auth[7:], data['room_id'], data['channel'], data['kind'], data['revision'], data['action'], data['data']))

    @bp.route('/organizations/api/v1/workspace/resource-image', methods=['GET', 'POST'])
    def resource_image():
        if request.headers.get('Origin') not in origins | {None}:
            raise OrgError('FORBIDDEN', 403)
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer ') or not auth[7:]:
            raise OrgError('LOGIN_REQUIRED', 401)
        if service is None:
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        images = service.conversation.context.resource_images
        keys = {'room_id', 'channel', 'id'} | ({'filename'} if request.method == 'POST' else set())
        if set(request.args) != keys or any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise OrgError('INVALID_REQUEST')
        args = request.args
        if request.method == 'POST':
            if request.headers.get('Origin') not in origins or request.content_type != 'application/octet-stream':
                raise OrgError('FORBIDDEN', 403)
            if request.content_length is None or request.content_length > 2 * 1024 * 1024:
                raise OrgError('FILE_INVALID', 400)
            return jsonify(images.upload(auth[7:], args['room_id'], args['channel'], args['id'], args['filename'], request.get_data()))
        raw, mime = images.download(auth[7:], args['room_id'], args['channel'], args['id'])
        return Response(raw, mimetype=mime, headers={'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox"})

    from .main_ai_control_web import register as register_main_ai_control
    register_main_ai_control(bp, service, origins)

    return bp
