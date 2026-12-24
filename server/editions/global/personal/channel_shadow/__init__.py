# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Sandbox-only adapter to the existing P1 observer. No outgoing transport."""
import hashlib
import os
from pathlib import Path
import re
import time

if __package__ == 'channel_shadow' and (Path(__file__).parent/'shadow_routing.py').exists():
    from . import shadow_routing as policy
else:
    from guduu_personal.models import shadow_routing as policy

FIELD = '_channel_shadow_v1'
MODE = Path(__file__).with_name('control') / 'enabled'


def active(actor):
    if not (os.environ.get(policy.SWITCH)==policy.VERSION
            and os.environ.get('PERSONAL_STRIPE_SANDBOX')=='1'
            and os.environ.get('PERSONAL_STRIPE_ENABLED')!='1'
            and re.fullmatch('[0-9a-f]{64}',actor)
            and actor==os.environ.get('PERSONAL_STRIPE_SANDBOX_ACTORS')):
        return False
    try:
        return MODE.read_bytes()==b'shadow-v1\n'
    except OSError:
        return False


def capture(doc, settings, actor, task, elapsed, *, manual, special):
    """Called in finally after generation. Observe the final meter, never the preliminary route."""
    if not active(actor) or doc.get('automatic') or FIELD in doc:
        return
    meter = settings.get('_meter')
    if not (meter and meter.dispatched and meter.owner==actor and meter.task==task
            and meter.purpose=='channel-mention' and meter.dispatch_authorization
            and re.fullmatch('[0-9a-f]{32}',meter.identity)):
        return
    route = settings.get('_selection') or {}
    advice = doc.get('conversation_judgment') or {}
    kind, tier = advice.get('task_type'), advice.get('difficulty')
    if meter.model != route.get('actual_model') or not route.get('policy_version') or not route.get('revision'):
        return
    hold = None
    if manual or route.get('reason')=='manual':
        hold = 'manual'
    elif special:
        hold = 'special_lane'
    elif kind in ('vision','video','long_context'):
        hold = 'modality'
    elif advice.get('unavailable_capabilities'):
        hold = 'capability'
    elif route.get('reason') not in ('task_difficulty','task_policy','legacy_policy'):
        hold = 'cloud_constraint'
    elif route.get('task_type')!=kind:
        hold = 'incomplete'
    result = policy.projection(policy.compare(kind,tier,hold=hold,
        tools=bool(advice.get('read_services') or advice.get('web_search')
                   or advice.get('intent')=='task_execution'),
        planning=advice.get('needs_planning') is True))
    if result is None:
        return
    version = hashlib.sha256((route['policy_version']+'|'+route['revision']).encode()).hexdigest()
    doc[FIELD] = dict(kind=kind, decision=result, attempt=meter.identity, version=version,
                      model=hashlib.sha256(meter.model.encode()).hexdigest(),
                      ms=min(86400000,max(0,int(elapsed*1000))))
