# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicitly started candidate index worker, not an app automation or task executor.
Only current canonical user facts are indexed. No chat-history scan or backfill.
"""
import fcntl, os, sys, time
import app as service
from guduu_personal.memory import memory_views
from guduu_personal.memory.natural_memory import Hindsight, compatible_account, enabled, state


def once():
    from guduu_personal.privacy import privacy_tasks
    if privacy_tasks.enabled():
        # Device-reviewed work is resumed inside its originating private task.
        return
    client=Hindsight(service.KEY)
    with service.database() as c:
        actors=[r['actor'] for r in c.execute('SELECT actor FROM accounts')]
    for actor in actors:
        if not enabled(actor,service.KEY,service.SERVER):continue
        with service.database() as c:
            a=service.account(c,actor)
            if 'natural_memory' not in a or not compatible_account(a):continue
            data=state(a);epoch=data['epoch'];facts=memory_views.live_facts(data);retired=list(data['retired']);indexed=data['indexed'] or data.get('index_error',False)
        # All external operations stay outside the account transaction.
        for old in retired:
            client.delete(actor,old)
            with service.database() as c:
                a=service.account(c,actor);current=state(a)
                current['retired']=[v for v in current['retired'] if v!=old];service.save(c,actor,a)
        if indexed:continue
        started=time.monotonic()
        try:
            client.retain(actor,epoch,facts)
        except Exception:
            # Partial/unknown extraction is quarantined in this epoch; no blind paid retry.
            with service.database() as c:
                a=service.account(c,actor);current=state(a)
                if current['epoch']==epoch:current['index_error']=True;service.save(c,actor,a)
            continue
        with service.database() as c:
            a=service.account(c,actor);current=state(a)
            if current['epoch']==epoch:
                current.update(indexed=True,index_error=False)
                current['metrics']['index_runs']+=1
                current['metrics']['index_ms']=current['metrics'].get('index_ms',0)+int((time.monotonic()-started)*1000)
                service.save(c,actor,a)
            # If a mutation won the race, its retired queue already owns this old bank.

if __name__=='__main__':
    if os.environ.get('PERSONAL_MEMORY_MODE')!='hindsight-candidate':raise SystemExit('Candidate mode required')
    with (service.ROOT/'natural-memory-worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            try:once()
            except Exception:print('Memory index unavailable; no message data logged.',file=sys.stderr)
            if '--once' in sys.argv:break
            time.sleep(10)
