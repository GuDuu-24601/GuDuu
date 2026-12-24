# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Correlate explicit confirmation requests without retaining tokens or bodies.

Observed metadata is diagnostic only, not proof that a human clicked a control.
The existing owner, scope, quote and permission checks remain authoritative.
"""
import hashlib
import json
import logging
import re
import uuid
from flask import has_request_context, request


def begin(action, quote):
    if not has_request_context():return
    if action not in ('task_budget_confirm','agent_budget_confirm') or not isinstance(quote,str) or not re.fullmatch('[a-f0-9]{32}',quote):return
    metadata={'trace':uuid.uuid4().hex,'action':action,'quote':quote,
              'user_agent_sha256':hashlib.sha256(request.headers.get('User-Agent','').encode()).hexdigest()}
    request.environ['guduu.budget_confirmation']=metadata
    logging.getLogger(__name__).warning('Budget confirmation requested %s',json.dumps(metadata,sort_keys=True))


def trace():
    if not has_request_context():return None
    return request.environ.get('guduu.budget_confirmation',{}).get('trace')


def finish(status):
    value=trace()
    if value:logging.getLogger(__name__).warning('Budget confirmation response %s',json.dumps({'trace':value,'status':status}))
