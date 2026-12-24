# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Observable product worker liveness; no claim about provider or phone delivery."""
import json
import time


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_worker(id INTEGER PRIMARY KEY CHECK(id=1),started REAL,finished REAL,document TEXT)')


def record(app,states,started,finished):
    with app.database() as c:
        c.execute('INSERT INTO personal_goal_worker VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET started=excluded.started,finished=excluded.finished,document=excluded.document',(started,finished,json.dumps(states,sort_keys=True)))


def health(c,now=None):
    now=time.time() if now is None else now
    r=c.execute('SELECT * FROM personal_goal_worker WHERE id=1').fetchone()
    if not r:return {'state':'not_observed','checked_at':now,'phone_delivery':'not_verified'}
    states=json.loads(r['document']);stale=now-r['finished']>300
    return {'state':'stale' if stale else 'degraded' if any(v!='ok' for v in states.values()) else 'running','last_cycle':r['finished'],'checked_at':now,'passes':states,'phone_delivery':'not_verified'}


def check(root, now=None):
    """Read-only supervisor probe; never imports the app or creates a database."""
    import sqlite3
    from pathlib import Path
    from contextlib import closing
    try:
        uri=(Path(root)/'personal.sqlite3').resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True,timeout=2)) as c:
            c.row_factory=sqlite3.Row
            result=health(c,now)
        return result
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        return {'state':'unavailable','phone_delivery':'not_verified'}


if __name__=='__main__':
    import os
    value=check(os.environ.get('PERSONAL_AI_DATA','/data'))
    print(json.dumps(value,sort_keys=True))
    raise SystemExit(0 if value['state']=='running' else 1)
