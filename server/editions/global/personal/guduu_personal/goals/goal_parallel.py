# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded scheduling of claimed independent reads; writes remain serial barriers."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from guduu_personal.goals import goal_operations

WIDTH = 2
MAX_ACTIONS = 10


def read_key(work):
    name = work['data']['operation']['name']
    if goal_operations.CATALOG.get(name, {}).get('predicate') != 'read_ready' or work.get('poll'):return None
    provider = name.split('.')[0]
    return work['actor'], 'google' if provider in ('gmail','calendar','drive') else provider


def execute(works, dispatch, settle):
    """No new grants/retries. Settle in order through existing durable journals."""
    batch = []
    count = 0
    def flush():
        nonlocal batch
        if len(batch) == 1: settle(batch[0], dispatch(batch[0]))
        elif batch:
            with ThreadPoolExecutor(max_workers=WIDTH, thread_name_prefix='goal-read') as pool:
                futures = [pool.submit(copy_context().run, dispatch, w) for w in batch]
                for w, future in zip(batch, futures):settle(w, future.result())
        batch = []
    for work in works:
        if count >= MAX_ACTIONS:raise ValueError('CLAIM_LIMIT_EXCEEDED')
        count += 1
        key = read_key(work)
        if key is None:
            flush();settle(work, dispatch(work));continue
        if any(read_key(w) == key for w in batch):flush()
        batch.append(work)
        if len(batch) == WIDTH:flush()
    flush()
    return count


def contract():
    return {'version':2, 'max_parallel_reads':WIDTH, 'max_claims_per_pass':MAX_ACTIONS,
            'scope':'independent approved DAG steps and goals; distinct account/provider pairs',
            'writes':'serial barriers', 'budget':'existing per-goal action grants; no new model calls',
            'cancellation':'check grant before dispatch; retain late evidence without completing paused goals',
            'recovery':'existing journals; uncertain dispatch is never automatically replayed'}
