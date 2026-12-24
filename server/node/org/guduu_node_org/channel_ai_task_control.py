# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read the versioned personal-task control contract from the configured site."""
import json
import os
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit
from .service import OrgError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configured_request_origin(transport_origin):
    """Separate operator-configured public Origin from the internal transport URL.

    No request/header can set this value. The personal service still enforces its
    original Origin, bearer, ownership, consent and budget checks.
    """
    value = os.environ.get('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN')
    if value is None:
        config_path = os.environ.get('GUDUU_IDENTITY_CONFIG')
        if not config_path:
            return transport_origin
        configured = json.loads(Path(config_path).read_text())
        if str((configured.get('personal_workspace') or {}).get('personal_origin', '')).rstrip('/') != transport_origin:
            return transport_origin
        value = configured.get('web_client_url')
        if value is None:
            return transport_origin
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password
            or parsed.path not in {'', '/'} or parsed.query or parsed.fragment
            or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
        raise ValueError('Explicit HTTPS personal request origin required')
    return value.rstrip('/')


def personal_control_reader(origin):
    parsed = urlsplit(origin)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc or parsed.username or parsed.password or parsed.path not in {'', '/'} or parsed.query or parsed.fragment:
        raise ValueError('Configured site origin required')
    origin = origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def read(token, room):
        try:
            request = Request(origin + '/personal-ai/api/v1/chat',
                data=json.dumps(dict(action='task_lifecycle_status', revision='', room=room)).encode(),
                headers={'Authorization':'Bearer ' + token, 'Origin':request_origin, 'Content-Type':'application/json'})
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
                raw = response.read(65537)
            if len(raw) > 65536:raise ValueError()
            value = json.loads(raw)
            if value.get('room') != room:raise ValueError()
            busy = value.get('foreground_busy', False)
            if type(busy) is not bool:raise ValueError()
            state = value['task_lifecycle']
            # Ordinary personal channels without a registered task retain their flow.
            if state is None:return dict(state='active', revision=0, stopped_at=0, foreground_busy=busy)
            control = state['execution_control']
            if control.get('version') != 1 or state['state'] not in {'active','ended','archived'} or type(control['revision']) is not int or control['revision'] < 0 or type(control['stopped_at']) not in (int,float) or not 0 <= control['stopped_at'] < 1e12:raise ValueError()
            return dict(state=state['state'], revision=control['revision'], stopped_at=control['stopped_at'], foreground_busy=busy)
        except Exception:
            raise OrgError('TASK_CONTROL_UNAVAILABLE',503) from None
    return read
