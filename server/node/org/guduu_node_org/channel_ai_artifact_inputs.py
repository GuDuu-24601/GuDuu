# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit immutable task inputs. No global search and no model-selected scope."""
import re
from sqlalchemy import select, update
from .channel_ai_schema import turns
from .channel_ai_contract import digest
from .service import OrgError
from . import channel_ai_tool_registry as registry


def resolve(agent, conn, token, target_snap, reference):
    c=agent.c
    if (type(reference)is not dict or set(reference)!={'room','task','id','sha256'} or
            type(reference['room'])is not str or not reference['room'].startswith('!') or len(reference['room'])>255 or
            any(type(reference[k])is not str or not re.fullmatch('[a-f0-9]{'+str(n)+'}',reference[k]) for k,n in [('task',32),('id',32),('sha256',64)])):
        raise OrgError('INVALID_ARTIFACT_REFERENCE')
    source_snap=c.authority.snapshot(token,reference['room'],reference['room'])
    source=agent.row(conn,reference['room'],reference['task'])
    if not source or source['state'] not in {'delivered','accepted'}:raise OrgError('ARTIFACT_SOURCE_UNAVAILABLE',409)
    saved=c.open(source)
    audience=c.authority.audience(target_snap)
    # Being allowed to read privately does not permit disclosure to a wider room.
    if not c.authority.visible(source_snap,saved['audience']) or not set(audience).issubset(saved['audience']):
        raise OrgError('ARTIFACT_AUDIENCE_MISMATCH',403)
    live_source=c.authority.audience(source_snap)
    if any(saved['audience'].get(member)!=epoch for member,epoch in live_source.items()) or not set(audience).issubset(live_source):
        raise OrgError('ARTIFACT_SOURCE_CHANGED',409)
    document=next((a for a in registry.documents(saved) if a['id']==reference['id'] and not a.get('source_task')),None)
    if not document or document['sha256']!=reference['sha256']:raise OrgError('ARTIFACT_SOURCE_CHANGED',409)
    versions=registry.documents(saved)
    latest=agent.row(conn,reference['room'])
    if latest and latest['state'] in {'delivered','accepted'}:
        latest_data=c.open(latest)
        if latest_data['audience']==saved['audience'] and c.authority.visible(source_snap,latest_data['audience']):
            versions=versions+registry.documents(latest_data)
    newer=any(a.get('parent')==document['id'] and not a.get('source_task') for a in versions)
    return dict(document,source_task=dict(reference),source_status=source['state'],source_has_newer=newer)


def attach(agent, token, room, plan_id, plan_digest, reference):
    c=agent.c
    with c.engine.begin() as conn:
        c.lock(conn,room,room)
        snap=c.authority.snapshot(token,room,room,write=True)
        if not snap['manager']:raise OrgError('FORBIDDEN',403)
        row=conn.execute(select(turns).where(*c.where(turns,room,room),turns.c.id==plan_id)).mappings().first()
        if not row or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint'] or row['status']!='succeeded' or agent.row(conn,room,plan_id):raise OrgError('TASK_CHANGED',409)
        data=c.open(row);plan=(data.get('result') or {}).get('plan')
        if not plan or digest(plan)!=plan_digest:raise OrgError('TASK_CHANGED',409)
        artifact=resolve(agent,conn,token,snap,reference)
        inputs=data.get('input_references',[])
        if reference not in inputs:
            if len(inputs)>=8:raise OrgError('ARTIFACT_REFERENCE_LIMIT',409)
            inputs.append(reference)
        data['input_references']=inputs
        data['input_reference_labels']=[dict(reference=r,title=resolve(agent,conn,token,snap,r)['title']) for r in inputs]
        conn.execute(update(turns).where(*c.where(turns,room,room),turns.c.id==plan_id).values(document=c.seal(row,data)))
    return artifact


def detach(agent, token, room, plan_id, plan_digest, identifier):
    c=agent.c
    with c.engine.begin() as conn:
        c.lock(conn,room,room);snap=c.authority.snapshot(token,room,room,write=True)
        row=conn.execute(select(turns).where(*c.where(turns,room,room),turns.c.id==plan_id)).mappings().first()
        if not row or row['status']!='succeeded' or not snap['manager'] or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint'] or agent.row(conn,room,plan_id):raise OrgError('TASK_CHANGED',409)
        data=c.open(row)
        if digest((data.get('result') or {}).get('plan'))!=plan_digest:raise OrgError('TASK_CHANGED',409)
        data['input_references']=[r for r in data.get('input_references',[]) if r['id']!=identifier]
        data['input_reference_labels']=[r for r in data.get('input_reference_labels',[]) if r['reference']['id']!=identifier]
        conn.execute(update(turns).where(*c.where(turns,room,room),turns.c.id==plan_id).values(document=c.seal(row,data)))
