# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import uuid
import pytest
from sqlalchemy import select, func
from guduu_node_org.schema import workspace_task_notification as notices
from guduu_node_org.task_notifications import listing
from guduu_node_org.service import OrgError
from test_workspace_channel_task import task, change
from test_workspace_channel_archive import archive
from test_workspace import linked


def test_events_are_recipient_bound_and_idempotent(task):
    tasks, channel, _, linked, _, definition = task
    request_id=str(uuid.uuid4())
    created=change(task,'create',request_id=request_id)
    change(task,'create',revision='',request_id=request_id)
    owner=listing(tasks,'test-token',linked[5])['items']
    assert [n['kind'] for n in owner]==['assigned']
    assert set(owner[0])=={'id','channel','kind','revision','created_at'}
    change(task,'start');change(task,'submit','Report')
    assert [n['kind'] for n in listing(tasks,'test-token',linked[5])['items']]==['assigned']
    linked[2][0]=linked[4](definition['reviewer'])
    assert {n['kind'] for n in listing(tasks,'test-token',linked[5])['items']}=={'assigned','review'}
    change(task,'reject','Fix report')
    linked[2][0]=linked[4](definition['owner'])
    assert {n['kind'] for n in listing(tasks,'test-token',linked[5])['items']}=={'assigned','returned'}
    change(task,'submit','Corrected report')
    linked[2][0]=linked[4](definition['reviewer']);change(task,'approve')
    assert 'completed' in {n['kind'] for n in listing(tasks,'test-token',linked[5])['items']}
    with tasks.service.engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(notices))==7


def test_left_or_rejoined_member_cannot_read_old_notifications(task):
    tasks, channel, child, linked, _, definition=task
    change(task,'create')
    linked[2][0]=linked[4](definition['reviewer'])
    child[4]['event_id']='$new-membership'
    assert listing(tasks,'test-token',linked[5])['items']==[]
    linked[3][0].remove(channel)
    assert listing(tasks,'test-token',linked[5])['items']==[]


def test_paging_is_bounded_and_rejects_bad_cursor(task):
    tasks, _, _, linked, _, _=task
    change(task,'create')
    with pytest.raises(OrgError):listing(tasks,'test-token',linked[5],'bad')
    assert listing(tasks,'test-token',linked[5])['next_cursor'] is None


def test_cursor_pages_do_not_repeat_events(task):
    from sqlalchemy import insert
    tasks, _, _, linked, _, _ = task
    change(task, 'create')
    with tasks.service.engine.begin() as conn:
        row = dict(conn.execute(select(notices).where(notices.c.recipient == task[5]['owner'])).mappings().first())
        for i in range(45):
            conn.execute(insert(notices).values(**{**row, 'id': f'{i:064x}', 'created_at': i + 1}))
    seen, cursor = set(), ''
    while True:
        page = listing(tasks, 'test-token', linked[5], cursor)
        assert len(page['items']) <= 20
        for item in page['items']:
            assert item['id'] not in seen
            seen.add(item['id'])
        cursor = page['next_cursor']
        if not cursor:
            break
    assert len(seen) == 46


