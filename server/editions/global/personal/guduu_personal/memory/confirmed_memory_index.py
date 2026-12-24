# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Device-reviewed semantic index of current confirmed records in private dialogue."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import re
import stat
import uuid

from guduu_personal.memory import history_recall
from guduu_personal.memory import memory
from guduu_personal.memory import memory_views
from guduu_personal.privacy.privacy_memory_transport import on_dispatch
from hindsight_adapter import Hindsight, Unavailable


_COHORT = '/platform/confirmed-index-actors-v1'


def enabled(actor, key, server):
    """Operator-owned live roster for confirmed records only."""
    from guduu_personal.memory import natural_memory
    if os.environ.get('PERSONAL_MEMORY_MODE') != 'hindsight-candidate':
        return False
    try:
        fd=os.open(_COHORT,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return natural_memory.enabled(actor,key,server)
    except OSError:
        return False
    with os.fdopen(fd,'rb') as roster:
        info=os.fstat(roster.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o022:
            return False
        data=roster.read(65537)
    if len(data)>65536:return False
    rows=data.splitlines()
    if not rows or rows[0]!=b'v1' or any(not re.fullmatch(b'[0-9a-f]{64}',v) for v in rows[1:]):
        return False
    return actor.encode() in rows[1:]


def snapshot(host, actor, account):
    records = [v for v in account.get('memories', []) if memory.eligible(v)]
    entries = sorted((v['id'],v['version'],v['content'],memory_views.explicit_source_turn(v)) for v in records)
    digest = hmac.new(host.KEY,json.dumps([actor,entries],ensure_ascii=False).encode(),hashlib.sha256).hexdigest()
    facts = [dict(id=key,content=text,turn=turn) for key,version,text,turn in entries]
    return digest,facts


def search(host, actor, query, revision):
    with host.database() as c:
        account = host.account(c,actor)
        if account['revision'] != revision:
            raise Unavailable('MEMORY_CHANGED')
        active=history_recall.settings(account)['enabled']
        if not active and not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmed_memory_indexes'").fetchone():
            return []
        fingerprint,facts = snapshot(host,actor,account) if active else (None,[])
        c.execute('CREATE TABLE IF NOT EXISTS confirmed_memory_indexes(actor TEXT, epoch TEXT, fingerprint TEXT, state TEXT, PRIMARY KEY(actor,epoch))')
        rows = list(c.execute('SELECT epoch,fingerprint,state FROM confirmed_memory_indexes WHERE actor=?',(actor,)))
        # A retired namespace can never become current, even if old text is re-entered.
        current = next((row for row in rows if row['fingerprint']==fingerprint and row['state'] in ('pending','ready','unknown')),None)
        # A delete whose outcome was unknown is retried below. Bank deletion is
        # idempotent (a missing bank reads as deleted), so retrying is safe.
        unconfirmed = [r['epoch'] for r in rows if r['state']=='delete_unknown']
        old = [r['epoch'] for r in rows if r['state']!='delete_unknown' and (current is None or r['epoch']!=current['epoch'])]
        if old:
            c.executemany("UPDATE confirmed_memory_indexes SET state='retired' WHERE actor=? AND epoch=?",[(actor,e) for e in old])
        if current is None and active:
            epoch,state = uuid.uuid4().hex,'pending'
            c.execute('INSERT INTO confirmed_memory_indexes VALUES(?,?,?,?)',(actor,epoch,fingerprint,state))
        elif current is not None:
            epoch,state = current['epoch'],current['state']
    if not active and not old and not unconfirmed:return []
    client = Hindsight(host.KEY)
    # Serialize cross-process index changes for this owner in the caller. Network I/O
    # takes place outside SQLite transactions. Pauses leave pending work recoverable.
    def mark(epoch, previous, new):
        with host.database() as c:
            changed=c.execute('UPDATE confirmed_memory_indexes SET state=? WHERE actor=? AND epoch=? AND state=?',
                              (new,actor,epoch,previous)).rowcount
            if changed!=1:raise Unavailable('MEMORY_CHANGED')

    for retired in unconfirmed+old:
        previous='delete_unknown' if retired in unconfirmed else 'retired'
        with on_dispatch(lambda:mark(retired,previous,'delete_unknown')):
            client.delete(actor,retired)
        with host.database() as c:
            c.execute("DELETE FROM confirmed_memory_indexes WHERE actor=? AND epoch=? AND state='delete_unknown'",(actor,retired))
    if not active:return []
    if state=='unknown':
        raise Unavailable('MEMORY_CLEANUP_REQUIRED')
    if state=='pending':
        with on_dispatch(lambda:mark(epoch,'pending','unknown')):
            client.retain(actor,epoch,facts)
        with host.database() as c:
            c.execute("UPDATE confirmed_memory_indexes SET state='ready' WHERE actor=? AND epoch=?",(actor,epoch))
    hits = client.recall(actor,epoch,query) if facts else []
    with host.database() as c:
        account = host.account(c,actor)
        if account['revision']!=revision or not history_recall.settings(account)['enabled'] or snapshot(host,actor,account)[0]!=fingerprint:
            raise Unavailable('MEMORY_CHANGED')
        by_id={v['id']:v for v in account.get('memories',[]) if memory.eligible(v)}
        return [{k:by_id[i][k] for k in ('id','version','content')} for i in dict.fromkeys(hits) if i in by_id][:8]


@contextmanager
def owner_lock(host, actor):
    import fcntl
    # The lock contains no content and is released even when confirmation pauses.
    lock_id=hashlib.sha256(actor.encode()).hexdigest()
    with (host.ROOT/('confirmed-index-'+lock_id+'.lock')).open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Unavailable('MEMORY_CHANGED') from None
        yield


def retrieve(host, actor, query, revision):
    from guduu_personal.billing import task_budget
    with owner_lock(host,actor):
        task_budget.capture_context()
        return search(host,actor,query,revision)
