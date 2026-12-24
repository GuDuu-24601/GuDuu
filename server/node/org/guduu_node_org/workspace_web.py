# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Same-origin JSON API; bearer authentication only, never Identity cookies."""
from flask import Blueprint, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from .service import OrgError


def blueprint(associations, *, origin, channel_invite_host=None):
    origins = {origin} if isinstance(origin, str) else set(origin)
    bp = Blueprint("workspace_associations", __name__, url_prefix="/organizations/api/v1")

    @bp.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Authorization"
        return response

    @bp.errorhandler(OrgError)
    def error(exc):
        response = jsonify(error=exc.code)
        response.status_code = exc.status
        if exc.retry_after is not None:
            response.headers['Retry-After'] = str(exc.retry_after)
        return response

    @bp.route("/workspace", methods=["GET", "POST"])
    def workspace():
        # No cross-origin browser API and no implicit cookie-based authentication.
        if request.headers.get("Origin") not in (origins | {None}):
            raise OrgError("FORBIDDEN", 403)
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise OrgError("LOGIN_REQUIRED", 401)
        if request.method == "POST":
            if request.headers.get("Origin") not in origins or not request.is_json:
                raise OrgError("FORBIDDEN", 403)
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) != {"room_id", "fingerprint", "consent"} or data["consent"] is not True:
                raise OrgError("INVALID_REQUEST")
            return jsonify(associations.inspect(header[7:], data["room_id"], prepare=True, fingerprint=data["fingerprint"]))
        if set(request.args) != {"room_id"} or len(request.args.getlist("room_id")) != 1:
            raise OrgError("INVALID_REQUEST")
        return jsonify(associations.inspect(header[7:], request.args["room_id"]))

    from .workspace_audit import WorkspaceAudit
    audit = WorkspaceAudit(associations)


    from .workspace_invite_codes import WorkspaceInviteCodes
    invite_codes = WorkspaceInviteCodes(associations)

    def code_token():
        if request.headers.get('Origin') not in (origins | {None}):
            raise OrgError('FORBIDDEN', 403)
        header = request.headers.get('Authorization', '')
        if not header.startswith('Bearer '):
            raise OrgError('LOGIN_REQUIRED', 401)
        if request.method == 'POST' and (request.headers.get('Origin') not in origins or not request.is_json):
            raise OrgError('FORBIDDEN', 403)
        if request.content_length is not None and request.content_length > 4096:
            raise OrgError('INVALID_REQUEST')
        return header[7:]


    @bp.route('/workspace/invite-codes', methods=['GET', 'POST'])
    def workspace_invite_codes():
        token = code_token()
        if request.method == 'GET':
            if set(request.args) != {'room_id'} or len(request.args.getlist('room_id')) != 1:
                raise OrgError('INVALID_REQUEST')
            return jsonify(invite_codes.listing(token, request.args['room_id']))
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get('consent') is not True:
            raise OrgError('INVALID_REQUEST')
        if data.get('action') == 'create' and set(data) == {'room_id', 'action', 'seconds', 'capacity', 'consent'}:
            return jsonify(audit.run(token, data['room_id'], 'invite_code.create', lambda: invite_codes.create(token, data['room_id'], data['seconds'], data['capacity'])))
        if data.get('action') == 'revoke' and set(data) == {'room_id', 'action', 'id', 'consent'}:
            return jsonify(audit.run(token, data['room_id'], 'invite_code.revoke', lambda: invite_codes.revoke(token, data['room_id'], data['id'])))
        raise OrgError('INVALID_REQUEST')

    @bp.route('/workspace/join-applications', methods=['POST'])
    def workspace_join_applications():
        token = code_token()
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get('consent') is not True:
            raise OrgError('INVALID_REQUEST')
        if data.get('action') in ('preview', 'submit') and set(data) == {'action', 'code', 'consent'}:
            return jsonify(invite_codes.apply(token, data['code'], submit=data['action'] == 'submit'))
        if data.get('action') in ('approve', 'reject', 'inspect') and set(data) == {'room_id', 'action', 'id', 'consent'}:
            return jsonify(audit.run(token, data['room_id'], 'application.' + data['action'], lambda: invite_codes.review(token, data['room_id'], data['id'], data['action'])))
        raise OrgError('INVALID_REQUEST')

    from .channel_invite_links import ChannelInviteLinks
    channel_links = ChannelInviteLinks(associations, channel_invite_host)

    @bp.route('/workspace/channel-invites', methods=['GET', 'POST'])
    def channel_invites():
        token = code_token()
        if request.method == 'GET':
            if set(request.args) != {'room_id', 'channel'} or any(len(request.args.getlist(key)) != 1 for key in request.args):
                raise OrgError('INVALID_REQUEST')
            return jsonify(channel_links.listing(token, request.args['room_id'], request.args['channel']))
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get('consent') is not True:
            raise OrgError('INVALID_REQUEST')
        common = {'room_id', 'channel', 'action', 'consent'}
        action = data.get('action')
        if action == 'create' and set(data) == common | {'seconds', 'capacity', 'mode', 'request_id'}:
            return jsonify(audit.run(token, data['room_id'], 'channel_invite.' + action, lambda: channel_links.create(token, data['room_id'], data['channel'], data['seconds'], data['capacity'], data['mode'], data['request_id'])))
        if action in ('pause', 'resume') and set(data) == common:
            return jsonify(audit.run(token, data['room_id'], 'channel_invite.' + action, lambda: channel_links.change(token, data['room_id'], data['channel'], action)))
        if action == 'revoke' and set(data) == common | {'id'}:
            return jsonify(audit.run(token, data['room_id'], 'channel_invite.' + action, lambda: channel_links.change(token, data['room_id'], data['channel'], action, data['id'])))
        if action in ('approve', 'reject', 'inspect') and set(data) == common | {'id'}:
            return jsonify(audit.run(token, data['room_id'], 'channel_invite.' + action, lambda: channel_links.review(token, data['room_id'], data['channel'], data['id'], action)))
        raise OrgError('INVALID_REQUEST')

    @bp.route('/workspace/channel-invite-use', methods=['POST'])
    def channel_invite_use():
        token = code_token()
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {'action', 'code', 'consent'} or data.get('consent') is not True or data.get('action') not in ('preview', 'submit'):
            raise OrgError('INVALID_REQUEST')
        return jsonify(channel_links.redeem(token, data['code'], data['action'] == 'submit'))


    return bp
