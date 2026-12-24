# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Manual P1 reports from a bounded, currently visible channel message window."""
import re
import time
from urllib.parse import quote
from guduu_personal.catalog import capability_reports as reports
from guduu_personal.memory import task_memory
from guduu_personal.channel.channel_identity import registry


def request(text, events, robot):
    name=next((e.get('content',{}).get('displayname','') for e in events if e.get('type')=='m.room.member' and e.get('state_key')==robot),'')
    value=text.strip()
    for prefix in (robot,'@'+name,name):
        if prefix and value.startswith(prefix):value=value[len(prefix):].lstrip(' :：,，')
    return reports.requested(value)


def collect(app,http,room,events,robot,text,key):
    match=re.search(r'(?:最近|近|last\s+)(\d{1,2})\s*(?:天|days?)',text,re.I)
    days=int(match[1]) if match else 7
    if not 1<=days<=30:raise ValueError('REPORT_WINDOW')
    members=[e for e in events if e.get('type')=='m.room.member' and e.get('content',{}).get('membership')=='join']
    # Report only messages visible since the current audience was formed.
    since=max([int((time.time()-days*86400)*1000)]+[e.get('origin_server_ts',int(time.time()*1000)) for e in members])
    names={e['state_key']:e.get('content',{}).get('displayname','成員') for e in members}
    response=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/messages',params={'dir':'b','limit':40},timeout=5)
    response.raise_for_status()
    known_robots={v.get('user_id') for v in registry()}|{robot}
    records=[];sources=[]
    for event in response.json().get('chunk',[]):
        if event.get('sender') in known_robots or event.get('sender') not in names or event.get('origin_server_ts',0)<since:continue
        # Exclude every bot, edits, redactions, unsupported files and the report request itself.
        if event.get('content',{}).get('co.guduu.personal_ai') or request(event.get('content',{}).get('body',''),events,robot):continue
        try:canonical=task_memory.canonical(app,http,room,event['event_id'])
        except (ValueError,KeyError):continue
        if canonical['timestamp']<since:continue
        records.append(canonical)
        sources.append(reports.source('頻道訊息 '+time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime(canonical['timestamp']/1000)),canonical['text'],requester=names[canonical['sender']],timestamp=canonical['timestamp'],url='https://matrix.to/#/'+quote(room,safe='')+'/'+quote(canonical['event'],safe='')))
        if len(records)>=20:break
    report=reports.prepare(key,sources)
    report.update(records=records,days=days,room=room)
    return report


def recheck(app,http,report):
    for old in report['records']:
        if task_memory.canonical(app,http,report['room'],old['event'])!=old:raise ValueError('REPORT_SOURCE_CHANGED')
