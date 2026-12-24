# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Commit an explicit conversational stage change to the original owner record."""
import uuid
from guduu_personal.goals import idea_board


def valid(value):
    return value is None or (type(value) is dict and set(value)=={'id','revision','stage','evidence'}
        and all(type(value[k]) is str for k in value)
        and idea_board.valid_id(value['id']) and idea_board.valid_id(value['revision'])
        and value['stage'] in ('inbox','aside') and 0<len(value['evidence'].strip())<=1000
        and '\x00' not in value['evidence'])


def apply(app,c,actor,text,decision,snapshot):
    if not decision or not valid(decision) or decision['evidence'] not in text:return None
    original=next((v for v in snapshot if v['id']==decision['id']),None)
    if not original or original.get('goal') or original['revision']!=decision['revision']:return None
    row=c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,decision['id'])).fetchone()
    if not row or row['revision']!=decision['revision']:return None
    value=app.unseal(actor,idea_board.KIND+decision['id'],row['document'])
    if value.get('goal') or value.get('stage') not in ('inbox','aside'):return None
    revision=row['revision']
    if value['stage']!=decision['stage']:
        value['stage']=decision['stage'];revision=str(uuid.uuid4())
        c.execute('UPDATE personal_ideas SET revision=?,document=? WHERE actor=? AND id=? AND revision=?',
            (revision,app.seal(actor,idea_board.KIND+decision['id'],value),actor,decision['id'],row['revision']))
    return {'id':decision['id'],'revision':revision,'stage':value['stage']}
