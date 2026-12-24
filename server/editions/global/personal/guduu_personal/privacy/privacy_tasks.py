# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted same-task privacy suspension. No provider admission while waiting."""
import hashlib
import json
from guduu_personal.billing import task_budget
from guduu_personal.privacy import privacy_pairing
from guduu_personal.privacy import privacy_boundary as boundary

class PrivacyPause(BaseException):
    def __init__(self,card):self.card=card

def enabled():return boundary.required()

def validate_card(value):
    if type(value) is not dict or value.get('schema')!='sovereign-egress-v1' or value.get('cloud_sent') is not False or value.get('review_required') is not True:raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
    digest=hashlib.sha256(json.dumps(value['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    if digest!=value['digest']:raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
    return {k:value[k] for k in ('schema','id','scope','target','payload','digest','expires_at','review_required','cloud_sent')}

def preflight(url,headers,payload):
    if not enabled():return
    if task_budget._context.get() is None:raise RuntimeError('LOCAL_PRIVACY_TASK_CONTEXT_REQUIRED')
    request=boundary._httpx.Request('POST',url,headers=headers,json=payload)
    body=boundary.envelope(request)
    from guduu_personal.channel import main_chat_send
    from guduu_personal.goals import goal_evidence_transport
    from guduu_personal.goals import routines
    from guduu_personal.channel import private_chat
    if main_chat_send.matches(url, payload) or goal_evidence_transport.authority(url,payload) or routines.authority(url,payload) or private_chat.authority(url,payload):
        # Sanitize before reserving. Authorization is recorded only for the final,
        # possibly budget-clamped request at consume_for_dispatch.
        preview=boundary.gateway('chat-preview', body)
        digest=hashlib.sha256(json.dumps(preview['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        if preview.get('scope')!=body['scope'] or preview.get('target')!=body['target'] or preview.get('digest')!=digest:
            raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
        return preview['payload']
    from guduu_personal.privacy import ordinary_turn
    if ordinary_turn.covers(url,payload):
        # Authorized by the user's own main-chat turn: no card, no gateway.
        return body['payload']
    return preflight_body(body,media=True)['payload']

def preflight_body(body, *, media):
    identity=task_budget.key('privacy-review',body)
    saved=task_budget.checkpoint(identity)
    if saved:
        card=saved['card']
        state=boundary.gateway('inspect',{'schema':card['schema'],'scope':card['scope'],'id':card['id']})
        if state.get('digest')!=card['digest']:raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
        if state.get('state')=='approved':return card
        if state.get('state')=='spent':raise RuntimeError('LOCAL_PRIVACY_REVIEW_SPENT')
        if state.get('state')=='pending':raise PrivacyPause({**card,'checkpoint':identity})
    card=validate_card(boundary.gateway('prepare',body))
    from guduu_personal.privacy import privacy_media_transport
    if media:
        previews=privacy_media_transport.previews(card['payload'])
        if previews:card['media_previews']=previews
    if card['scope']!=body['scope'] or card['target']!=body['target']:raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
    task_budget.checkpoint(identity,{'card':card},write=True)
    raise PrivacyPause({**card,'checkpoint':identity})

def project(doc,status):
    if status!='privacy_paused':return None
    card=doc.get('privacy_review')
    if not card:return None
    return {k:v for k,v in card.items() if k!='checkpoint'}

def resume(host,c,actor,account,body):
    action=body['action'];fields={'action','revision','thread','id'}
    if action=='privacy_confirm':
        fields|={'review_id','digest'}
        if privacy_pairing.required():fields.add('device_proof')
    if set(body)!=fields or action not in ('privacy_confirm','privacy_refresh','privacy_cancel') or not enabled():raise host.Rejected('INVALID_REQUEST')
    if body['revision']!=account['revision'] or body['thread']!=account['thread']:raise host.Rejected('CHANGED',409)
    row=c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',(actor,account['thread'],body['id'])).fetchone()
    if not row:raise host.Rejected('NOT_FOUND',404)
    if row['status']!='privacy_paused':return None
    doc=host.unseal(actor,row['id'],row['document'])
    if action=='privacy_cancel':
        if task_budget.enabled():host.stripe_billing.store(host.ROOT).close_task(actor,row['id'],'cancelled')
        task_budget.cleanup(c,actor,row['id'])
        for name in ('privacy_review','budget_request','budget_prepared','budget_context'):doc.pop(name,None)
        c.execute("UPDATE turns SET status='stopped',document=? WHERE actor=? AND id=?",(host.seal(actor,row['id'],doc),actor,row['id']))
        return None
    if doc.get('budget_context')!=task_budget.account_fingerprint(account):raise host.Rejected('TASK_CONTEXT_CHANGED',409)
    if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise host.Rejected('NOT_READY',409)
    card=doc['privacy_review']
    if action=='privacy_confirm':
        if body['review_id']!=card['id'] or body['digest']!=card['digest']:raise host.Rejected('PRIVACY_REVIEW_CHANGED',409)
        if privacy_pairing.required():doc['privacy_device_approval']=privacy_pairing.verify_review(host,c,actor,body)
        try:result=boundary.gateway('approve',{'schema':card['schema'],'scope':card['scope'],'id':card['id'],'digest':card['digest'],'reviewed':True})
        except RuntimeError:raise host.Rejected('PRIVACY_REVIEW_UNAVAILABLE',409) from None
        if result.get('approved') is not True:raise host.Rejected('PRIVACY_REVIEW_UNAVAILABLE',409)
    else:
        c.execute('DELETE FROM budget_checkpoints WHERE owner=? AND task=? AND identity=?',(actor,row['id'],card['checkpoint']))
    return doc


def consume_for_dispatch(url,headers,payload):
    from guduu_personal.channel import main_chat_send
    from guduu_personal.goals import goal_evidence_transport
    from guduu_personal.goals import routines
    from guduu_personal.channel import private_chat
    if main_chat_send.matches(url, payload) or goal_evidence_transport.authority(url,payload) or routines.authority(url,payload) or private_chat.authority(url,payload):
        body = boundary.envelope(boundary._httpx.Request('POST', url, headers=headers, json=payload))
        receipt = boundary.gateway('chat-send', body)
        from guduu_personal.context import private_chat_context
        authority = 'private_context_send' if payload['messages'][0]['content'] in (private_chat_context.PROMPT, private_chat_context.TOOLS_PROMPT) else 'current_conversation_send'
        if goal_evidence_transport.authority(url,payload):authority='goal_evidence_analysis'
        if routines.authority(url,payload):authority='routine_run'
        if private_chat.authority(url,payload):authority='private_chat_mention'
        if receipt.get('authority') != authority or receipt.get('scope') != body['scope'] or receipt.get('target') != body['target']:
            raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
    try:return boundary.consume_for_dispatch(url,headers,payload)
    except RuntimeError as exc:
        if str(exc)=='LOCAL_PRIVACY_REVIEW_REQUIRED':
            # Expiration between inspect and consume suspends again, before dispatch.
            # Spent/unknown outcomes remain errors; never grant an automatic replay.
            preflight(url,headers,payload)
        raise
