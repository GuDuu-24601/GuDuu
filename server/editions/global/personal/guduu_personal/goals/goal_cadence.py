# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-local review cadence and foreground-first admission, without model calls."""
import math
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from guduu_personal.goals import goal_followup

# Start hour inclusive, interval in minutes; covers the complete local day.
DEFAULT_PERIODS = [{'start':0,'minutes':180},{'start':8,'minutes':30},
                   {'start':12,'minutes':60},{'start':14,'minutes':30},
                   {'start':20,'minutes':60},{'start':23,'minutes':180}]


def valid_periods(value):
    return (type(value) is list and 1 <= len(value) <= 24
            and all(type(p) is dict and set(p)=={'start','minutes'}
                    and type(p['start']) is int and 0<=p['start']<=23
                    and type(p['minutes']) is int and 15<=p['minutes']<=720 for p in value)
            and value[0]['start']==0
            and [p['start'] for p in value]==sorted(set(p['start'] for p in value)))


def interval_seconds(settings,at):
    hour=datetime.fromtimestamp(at,ZoneInfo(settings['timezone'])).hour
    periods=settings.get('review_periods',DEFAULT_PERIODS)
    return next(p['minutes'] for p in reversed(periods) if hour>=p['start'])*60


def policy(app,c,actor,now,settings=None):
    settings=goal_followup.settings(app,c,actor) if settings is None else settings
    hour=datetime.fromtimestamp(now,ZoneInfo(settings['timezone'])).hour
    return dict(interval_seconds=interval_seconds(settings,now),timezone=settings['timezone'],
                review_periods=settings.get('review_periods',DEFAULT_PERIODS),
                quiet=goal_followup.quiet(hour,settings['quiet_start'],settings['quiet_end']),chat_priority=True)


# Every time-zone offset is a multiple of 15 minutes, so the local hour (and
# therefore the interval) is constant inside each 900-second UTC block.
BLOCK=900


def next_check(app,c,actor,started,settings=None):
    """Re-evaluate across time-band boundaries (including DST) with one settings read.

    This avoids a night-time 3h interval delaying the first morning check until
    10:00. Results equal a minute-by-minute scan, computed per 15-minute block.
    """
    settings=goal_followup.settings(app,c,actor) if settings is None else settings
    interval=lambda at:interval_seconds(settings,at)
    candidate=started+interval(started)
    # Minute-aligned cursors strictly after started and before candidate.
    cursor=(int(started)//60+1)*60
    block=cursor//BLOCK*BLOCK
    while block<candidate:
        due=max(cursor,block,math.ceil((started+interval(block))/60)*60)
        if due<min(block+BLOCK,candidate):return due
        block+=BLOCK
    # A boundary can lengthen the interval too; advance on the candidate's minute grid.
    while True:
        wait=interval(candidate)
        if candidate-started>=wait:return candidate
        end=(int(candidate)//BLOCK+1)*BLOCK
        step=math.ceil((started+wait-candidate)/60)*60
        candidate+=step if candidate+step<end else math.ceil((end-candidate)/60)*60


# Absolute orphan bound of a pending turn, matching app.expire_pending. Only a
# client snapshot marks such turns uncertain; background workers must not treat
# an orphan left by a crash as an active foreground chat forever.
PENDING_ORPHAN_SECONDS = 510


def chat_busy(c,actor,now=None):
    # Pending turns are durable and actor-scoped, covering all foreground chats.
    # Read-only: the worker never rewrites or replays a turn.
    now=time.time() if now is None else now
    return bool(c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending' AND created>=? LIMIT 1",
                          (actor,now-PENDING_ORPHAN_SECONDS)).fetchone())
