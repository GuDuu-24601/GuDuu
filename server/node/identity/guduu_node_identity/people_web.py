# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated local directory API. Queries stay in POST bodies, never access-log URLs."""
import time
from flask import Blueprint, request, jsonify
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import select
from . import schema
from .security_history import history
from guduu_node_org.service import OrgError
from .people import PeopleDirectory
from .store import IdentityStore


def blueprint(engine, verifier, origins, allowed=lambda address: True, clock=time.time):
    bp = Blueprint('people_directory', __name__, url_prefix='/organizations/api/v1/people')
    directory = PeopleDirectory(engine, verifier.server_name, allowed)
    store = IdentityStore(engine)

    @bp.after_request
    def private(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Vary'] = 'Authorization'
        return response

    @bp.errorhandler(OrgError)
    def error(exc):
        return jsonify(error=exc.code), exc.status

    @bp.errorhandler(SQLAlchemyError)
    def unavailable(exc):
        return jsonify(error='DIRECTORY_UNAVAILABLE'), 503

    def actor():
        if request.headers.get('Origin') not in origins | ({None} if request.method == 'GET' else set()):
            raise OrgError('FORBIDDEN', 403)
        header = request.headers.get('Authorization', '')
        if not header.startswith('Bearer '):
            raise OrgError('LOGIN_REQUIRED', 401)
        address = verifier.account(header[7:])
        if not allowed(address):
            raise OrgError('FORBIDDEN', 403)
        if store.hit_rate('people:' + address, 60, int(clock())) > 30:
            raise OrgError('RATE_LIMITED', 429)
        return address

    @bp.route('/profile', methods=['GET', 'POST'])
    def profile():
        address = actor()
        try:
            if request.method == 'GET':
                return jsonify(directory.me(address))
            if not request.is_json:
                raise ValueError('INVALID_REQUEST')
            return jsonify(directory.save(address, request.get_json(silent=True)))
        except ValueError as exc:
            return jsonify(error=str(exc)), 409 if str(exc) == 'PROFILE_CHANGED' else 400
        except RuntimeError:
            return jsonify(error='DIRECTORY_UNAVAILABLE'), 503

    @bp.route('/introduction', methods=['GET', 'POST'])
    def introduction():
        address = actor()
        try:
            if request.method == 'GET':
                return jsonify(directory.introduction(address))
            data = request.get_json(silent=True) if request.is_json else None
            result = directory.save_introduction(address, data)
            actor()
            return jsonify(result)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409 if str(exc) == 'PROFILE_CHANGED' else 400

    @bp.post('/introduction/read')
    def read_introduction():
        actor()
        data = request.get_json(silent=True) if request.is_json else None
        if type(data) is not dict or set(data) != {'user_id'} or type(data['user_id']) is not str:
            raise OrgError('INVALID_REQUEST')
        user = data['user_id']
        suffix = ':' + verifier.server_name
        if not user.startswith('@') or not user.endswith(suffix) or len(user) > 255:
            raise OrgError('INVALID_REQUEST')
        try:
            result = directory.introduction(user[1:-len(suffix)])
            actor()
            return jsonify(bio=result['bio'])
        except ValueError:
            raise OrgError('PROFILE_UNAVAILABLE', 404) from None

    def security_owner():
        address = actor()
        with engine.connect() as conn:
            valid = conn.execute(select(schema.account.c.address).where(
                schema.account.c.address == address, schema.account.c.kind == 'person',
                schema.account.c.status == 'active')).first()
        if not valid:
            raise OrgError('FORBIDDEN', 403)
        return address

    @bp.get('/security')
    def security():
        address = security_owner()
        if request.args:
            raise OrgError('INVALID_REQUEST')
        with engine.connect() as conn:
            row = conn.execute(select(schema.email.c.email, schema.email.c.verified_at)
                .where(schema.email.c.address == address)).mappings().first()
        result = dict(email=row['email'] if row else None,
            email_verified=bool(row and row['verified_at'] > 0),
            login_method='email_code' if row and row['verified_at'] > 0 else 'external_or_unknown')
        if security_owner() != address:
            raise OrgError('LOGIN_REQUIRED', 401)
        return jsonify(result)

    @bp.post('/security/history')
    def security_events():
        address = security_owner()
        data = request.get_json(silent=True) if request.is_json else None
        if request.args or type(data) is not dict or set(data) != {'before'}:
            raise OrgError('INVALID_REQUEST')
        try:
            result = history(engine, address, data['before'])
        except ValueError:
            raise OrgError('INVALID_REQUEST') from None
        if security_owner() != address:
            raise OrgError('LOGIN_REQUIRED', 401)
        return jsonify(result)

    @bp.post('/numbers')
    def numbers():
        address = security_owner()
        data = request.get_json(silent=True) if request.is_json else None
        if request.args or type(data) is not dict or set(data) != {'ids'}:
            raise OrgError('INVALID_REQUEST')
        try:
            result = directory.numbers(data['ids'])
        except ValueError:
            raise OrgError('INVALID_REQUEST') from None
        if security_owner() != address:
            raise OrgError('LOGIN_REQUIRED', 401)
        return jsonify(people=result)

    @bp.post('/search')
    def search():
        address = actor()
        data = request.get_json(silent=True) if request.is_json else None
        if type(data) is not dict or set(data) != {'query'}:
            raise OrgError('INVALID_REQUEST')
        try:
            return jsonify(people=directory.search(address, data['query']))
        except ValueError:
            raise OrgError('INVALID_QUERY') from None

    return bp
