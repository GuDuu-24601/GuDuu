# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-scoped connector discovery and task receipts. Never grants access."""
from functools import lru_cache
from pathlib import Path

from guduu_personal.catalog import launch_policy, capability_catalog
from guduu_personal.connectors import connector_registry
from guduu_personal.connectors import connector_task_adapter as adapters
from guduu_personal.connectors import connector_tools
from guduu_personal.execution.tool_protocol import Tool


@lru_cache(maxsize=1)
def guide():
    path = Path(__file__).resolve().parents[2] / 'product_skills/guduu-connectors/SKILL.md'
    return path.read_text(encoding='utf-8').split('---', 2)[2].strip()


def active(doc):
    judgment = doc.get('conversation_judgment') or {}
    return bool(doc.get('connection_task_id') or connector_tools.requested(judgment)
                or judgment.get('connection', 'none') != 'none' or judgment.get('email_compose'))


def describe(account, service):
    if service not in connector_tools.SERVICES:
        raise ValueError('UNKNOWN_CONNECTOR')
    if not launch_policy.service_allowed(service):
        return dict(service=service, state='not_released', readable=False, operations=[])
    provider = connector_tools.PROVIDERS[service]
    state = adapters.state(account, service)
    configured, readable = bool(state.get('configured')), state['readable']
    spec = connector_registry.SERVICES[service]
    status = 'not_configured' if not configured else (
        'permission_required' if not readable and state.get('status') == 'connected' else state.get('status'))
    result = dict(service=service, provider=provider, state=status, configured=configured,
                  readable=readable, operations=['status'], provider_read_verified=False)
    card = connector_registry.card(service, state)
    if card:
        result['authorization_card'] = card
    if readable:
        result['operations'].append('read')
    result['scope'] = spec.reads
    return result


def tools(reader, background):
    def live(service=None):
        with reader.app.database() as c:
            account = reader.app.account(c, reader.actor)
            if not account.get('enabled'):
                raise ValueError('ACCOUNT_DISABLED')
            if service:
                return describe(account, service)
            return [describe(account, s) for s in connector_tools.SERVICES if launch_policy.service_allowed(s)]

    def capabilities(args):
        result = live(args['service'])
        if result['state'] != 'not_released':
            result['guidance'] = guide()
            result['direct_read_offered'] = args['service'] in reader.connector_services
        return result

    def authorize(args):
        result = live(args['service'])
        return {k:result[k] for k in ('service','state','authorization_card','readable') if k in result}

    def write_contract(args):
        # Return only routes actually published for this account. Model tools
        # never own the confirm, consent, payload or dispatch parameters.
        with reader.app.database() as c:
            account = reader.app.account(c, reader.actor)
            if not account.get('enabled'):
                raise ValueError('ACCOUNT_DISABLED')
            rows = capability_catalog.project(account)['items']
        row = next((v for v in rows if v['id'] == args['operation'] and
                    ('connector_write_prepare' in v.get('actions', []) or v['id'] == 'gmail.send')), None)
        if not row:
            raise ValueError('WRITE_NOT_RELEASED')
        return dict(executed=False, requires_confirmation=True,
                    contract={k:row[k] for k in ('id','state','reason','limits','verification','actions') if k in row})

    def verify(args):
        with reader.app.database() as c:
            if not reader.app.account(c,reader.actor).get('enabled'):
                raise ValueError('ACCOUNT_DISABLED')
        if 'id' in args:
            from guduu_personal.connectors import connector_write_journal as journal
            if not launch_policy.allowed('actions','connector_write_status'):
                raise ValueError('WRITE_NOT_RELEASED')
            with reader.app.database() as c:
                try:
                    row, data = journal.load(reader.app,c,reader.actor,args['id'])
                except reader.app.Rejected:
                    raise ValueError('WRITE_NOT_FOUND') from None
                if not journal.source_allowed(c,reader.actor,data):
                    raise ValueError('WRITE_NOT_FOUND')
                return dict(operation=data['operation'], state=row['state'], receipt=bool(data.get('receipt')),
                            automatic_retry=False)

        from guduu_personal.connectors import connection_tasks
        with reader.app.database() as c:
            task = connection_tasks.project(reader.app, c, reader.actor, reader.doc.get('connection_task_id'))
            if not task or task['source_turn'] != reader.identity or task['thread'] != reader.thread:
                raise ValueError('NO_CURRENT_CONNECTOR_TASK')
            result = task.get('result') or {}
            return dict(service=task['service'], state=task['state'], error=task['error'],
                        verified=result.get('status') == 'ready', count=len(result.get('items', [])),
                        partial=result.get('partial', False))

    service = {'service':dict(description='Service from connector_list',required=True,max=24)}
    result = [Tool('connector_list','List available services and grants without reading data.',{},
                   background(lambda _:live())),
              Tool('connector_capabilities','Inspect one service and its usage rules.',service,background(capabilities))]
    if active(reader.doc) or reader.connector_services:
        result += [Tool('connector_status','Check a service grant, not provider contents.',service,
                        background(lambda args:live(args['service']))),
                   Tool('connector_authorize','Inspect the required user authorization card. Cannot approve or start OAuth.',
                        service,background(authorize))]
    if active(reader.doc) and launch_policy.allowed('actions','connector_write_prepare'):
        result.append(Tool('connector_write','Inspect a confirmed-write contract only. Never submits or confirms.',
                           {'operation':dict(description='Published operation ID',required=True,max=64)},background(write_contract)))
    if reader.doc.get('connection_task_id') or (active(reader.doc) and launch_policy.allowed('actions','connector_write_status')):
        result.append(Tool('connector_verify','Read the current task receipt or a saved write status. No retry.',
                           {'id':dict(description='Optional ID from connector_write_list',max=32)},background(verify)))
    return result


def failure(task, surface):
    language = ((surface or {}).get('settings') or {}).get('language', 'en')
    service = {'gmail':'Gmail','youtube':'YouTube','x':'X','drive':'Google Drive',
               'calendar':'Google Calendar'}.get(task['service'], task['service'].title())
    if task.get('error') == 'refresh_busy':
        messages = ('Access is being refreshed. Try the saved card shortly.',
                    '正在刷新授權，請稍後在原卡片重試。', '正在更新授權，請稍後在原卡片重試。',
                    '認証情報を更新中です。しばらくしてからカードで再試行してください。',
                    '인증 정보를 갱신하고 있습니다. 잠시 후 카드에서 다시 시도하세요.')
    elif task.get('error') == 'privacy_review_required':
        messages = ('The privacy review could not finish. No read was verified. Use the task card to request review again.',
                    '隱私審核未完成，未取得讀取結果。請在任務卡片上重新發起審核。',
                    '隱私審核未完成，未取得讀取結果。請在任務卡片上重新發起審核。',
                    'プライバシー確認が完了していません。この会話で読み取りの確認を再度リクエストしてください。',
                    '개인정보 검토가 완료되지 않았습니다. 이 대화에서 다시 검토를 요청하세요.')
    else:
        messages = ('I could not verify the read. The task is saved. Use the card to retry.',
                    '這次未能取得讀取結果，任務已保留。可以在下方卡片重試。',
                    '這次未能取得讀取結果，任務已保留。可以在下方卡片重試。',
                    '読み取り結果を確認できませんでした。保存したタスクのカードから再試行できます。',
                    '읽기 결과를 확인하지 못했습니다. 저장된 작업 카드에서 다시 시도하세요.')
    return service + ' · ' + messages[{'zh-Hans':1,'zh-Hant':2,'ja':3,'ko':4}.get(language,0)]
