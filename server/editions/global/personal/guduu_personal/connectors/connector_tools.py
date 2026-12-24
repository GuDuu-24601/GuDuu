# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded read-only connector adapters; actors and grants are host-owned."""
import guduu_personal.domain_imports as importlib
import json
from guduu_personal.catalog import capability_catalog

from guduu_personal.connectors import connector_registry

SERVICES = tuple(connector_registry.SERVICES)
PROVIDERS = {name: spec.provider for name, spec in connector_registry.SERVICES.items()}


def module(service):
    if service not in SERVICES:raise ValueError('UNKNOWN_CONNECTOR')
    return importlib.import_module(PROVIDERS[service]+'_connection')


def binding(account,service):
    adapter=module(service)
    return {'generation':adapter.binding(account),'scope':adapter.projection(account)}


def requested(judgment):
    # The route sees current user text, not attachment/connector instructions.
    result=set((judgment or {}).get('read_services',[]))&set(SERVICES)
    legacy=(judgment or {}).get('connection')
    if legacy in ('gmail','x'):result.add(legacy)
    from guduu_personal.catalog import launch_policy
    return sorted(s for s in result if launch_policy.service_allowed(s))


def readable(account):
    """Released services the owner has connected with a read grant. A grant is not a request to read."""
    from guduu_personal.catalog import launch_policy
    states=capability_catalog.connections(account)
    return sorted(name for name,spec in connector_registry.SERVICES.items()
                  if launch_policy.service_allowed(name) and (states.get(spec.provider) or {}).get(spec.scope))


def status(account,service):
    from guduu_personal.catalog import launch_policy
    if launch_policy.policy() is not None and not launch_policy.service_allowed(service):
        return {'service':service,'state':'not_released','recovery':'This service is not part of the current release; no connection step is available.'}
    provider=PROVIDERS.get(service,service)
    states=capability_catalog.connections(account)
    if provider not in states:raise ValueError('UNKNOWN_CONNECTOR')
    return {'service':service,'state':states[provider],'recovery':'Open the existing connector settings or service authorization card; status inspection does not read content.'}


def read(app,actor,service,arguments,prior):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.service_allowed(service):raise ValueError(launch_policy.ERROR)
    adapter=module(service);identifier=arguments.get('id','');query=arguments.get('query','')
    if identifier and service not in ('notion','slack','dropbox','calendar','drive'):raise ValueError('UNSUPPORTED_DETAIL')
    if query and service not in ('notion','drive'):raise ValueError('UNSUPPORTED_QUERY')
    if identifier:
        ids={v.get('id') for r in prior.values() if r.get('connector')==service and not r.get('detail')
             for v in r.get('payload',{}).get('items',[]) if type(v) is dict}
        if identifier not in ids:raise ValueError('ID_NOT_IN_AUTHORIZED_INDEX')
    if service in ('calendar','drive'):
        from guduu_personal.connectors import google_workspace
        value=google_workspace.read(app,actor,service,identifier,query)
    elif service=='gmail':value=adapter.gmail_read(app,actor)
    elif service in ('youtube','x'):value=adapter.read(app,actor)
    elif service=='notion':value=adapter.read(app,actor,{'action':'notion_page','page_id':identifier} if identifier else {'action':'notion_search','query':query})
    elif service=='slack':value=adapter.read(app,actor,{'action':'slack_history','channel':identifier} if identifier else {'action':'slack_list','cursor':''})
    else:
        path=''
        if identifier:
            item=next(v for r in prior.values() if r.get('connector')=='dropbox' for v in r.get('payload',{}).get('items',[]) if v.get('id')==identifier)
            if not item.get('folder'):raise ValueError('DROPBOX_METADATA_ONLY')
            path=item['path']
        value=adapter.read(app,actor,{'action':'dropbox_list','path':path,'cursor':''})
    # Provider tokens/cursors never enter model context. Original scoped adapters
    # already sanitize content; keep a smaller explicit model-facing page.
    value={k:v for k,v in value.items() if k!='cursor'}
    if type(value.get('items')) is list and len(value['items'])>10:value={**value,'items':value['items'][:10],'partial':True}
    return value


def authorize(app,actor,results):
    for result in results.values():
        service=result.get('connector');identifier=result.get('detail')
        if identifier and service in ('calendar','drive'):
            from guduu_personal.connectors import google_workspace
            with app.database() as c:account=app.account(c,actor)
            if google_workspace.binding(account,service)!=result['binding']['generation']:raise RuntimeError('CONNECTOR_CHANGED')
            google_workspace.read(app,actor,service,identifier)
            continue
        if not identifier or service not in ('notion','slack'):continue
        adapter=module(service);token,generation=adapter.access(app,actor)
        if generation!=result['binding']['generation']:raise RuntimeError('CONNECTOR_CHANGED')
        if service=='notion':
            page=adapter.call('GET','https://api.notion.com/v1/pages/'+identifier,token=token)
            if str(page.get('id','')).replace('-','')!=identifier.replace('-','') or page.get('archived') or page.get('in_trash'):raise RuntimeError('CONNECTOR_SOURCE_REMOVED')
        else:
            info=adapter.call('GET','https://slack.com/api/conversations.info',token=token,params={'channel':identifier}).get('channel',{})
            if not info.get('is_member') or info.get('is_private') or info.get('is_archived'):raise RuntimeError('CONNECTOR_SCOPE_REVOKED')
    if any(v.get('connector') for v in results.values()) and app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
