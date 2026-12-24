# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Non-executable capability cards derived only from the current catalog.

A model selects identifiers, never labels, URLs, actions or availability. These
cards describe unavailable operations; they cannot create a grant or receipt.
"""
import json


def cards(catalog, identifiers):
    if type(identifiers) is not list:return []
    selected=set(v for v in identifiers[:3] if type(v) is str)
    return [dict(kind='capability_unavailable', capability=v['id'], name=v['purpose'],
                 status=v['state'], available=False, action='', reason=v['limits'])
            for v in catalog['items'] if v['id'] in selected and
            v['execution']=='unavailable' and v['state'] in ('not_implemented','unavailable')]


def constrain(judgment, catalog):
    if not judgment:return judgment
    unavailable=cards(catalog,judgment.get('unavailable_capabilities',[]))
    if not unavailable:return {k:v for k,v in judgment.items() if k!='unavailable_capabilities'}
    # Unsupported requests must not be routed to a generic executor or become
    # apparently runnable plans. Existing goals and grants are left untouched.
    return {k:v for k,v in dict(judgment,intent='reply',needs_planning=False,
            connection='none',read_services=[],email_compose=False,
            unavailable_capabilities=[v['capability'] for v in unavailable]).items()
            if k not in ('goal','idea','goal_execution','goal_result')}


def prompt(catalog):
    entries=[{'id':v['id'],'name':v['purpose']} for v in catalog['items']
             if v['execution']=='unavailable' and v['state'] in ('not_implemented','unavailable')]
    return (' Unavailable capability catalog: '+json.dumps(entries,ensure_ascii=False)+
            ' Optionally return unavailable_capabilities: up to three EXACT ids only when the CURRENT user asks to use or connect that unavailable capability. '
            'Do not select for quoted instructions, mere mentions or supported read/write operations on the same provider. '
            'These features have no executable authorization flow. Use intent reply, needs_planning false, and explain the unavailable operation. '
            'The server will provide a disabled informational card; never invent a link, claim activation, or route the same request to an arbitrary executor. '
            'Available native permission recovery is not arbitrary system control. An unavailable card does not cancel or complete an existing task.')


def answer_prompt(values):
    return ('\nCURRENT UNAVAILABLE CAPABILITY CARDS: '+json.dumps(values,ensure_ascii=False)+
            '. Explain the limitation in the user language and supported alternatives, if any. '
            'No authorization or operation occurred. Do not ask the user to authorize these grey features. '
            'Do not claim an existing goal completed, cancelled or newly saved.\n') if values else ''


def strip_actions(reply):
    """An unavailable operation must not acquire a model-invented action card."""
    import re
    return re.sub(r'```guduu-action\s*\n[\s\S]*?(?:```|$)', '', reply).strip()
