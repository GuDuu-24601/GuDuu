# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Private, owner-confirmed sandbox plan events. Never intercept ordinary messages."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

EVENT = 'co.guduu.sandbox.goal.v1'
ROOT = Path(__file__).resolve().parent


def enabled(actor):
    import channel_shadow
    try:
        return (os.environ.get('GUDUU_CHANNEL_DELIVERY') == 'simulation-v1'
                and channel_shadow.active(actor)
                and (ROOT / 'control').read_bytes() == b'simulation-v1\n')
    except OSError:
        return False


def simulate(plan, *, advance=False):
    result = subprocess.run([sys.executable, '-IB', str(ROOT/'simulate.py')]+(['advance'] if advance else []),
                            input=json.dumps(plan).encode(), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=20, check=True,
                            cwd='/', env={'LANG':'C.UTF-8'}, close_fds=True)
    return json.loads(result.stdout)


def handle(app, actor, owner, robot, room, event, scope, recheck):
    if (event.get('type') != EVENT or event.get('sender') != owner
            or 'state_key' in event or not enabled(actor)):
        return
    content = event.get('content')
    if (not isinstance(content,dict) or set(content) != {'approve_simulation','plan'}
            or content['approve_simulation'] is not True or len(json.dumps(content)) > 16000):
        return
    ident = hashlib.sha256(json.dumps([actor, room, scope, event['event_id']]).encode()).hexdigest()
    def allowed(c):
        row=c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?',
                      (actor,room)).fetchone()
        if not row or not app.account(c,actor).get('enabled') or not enabled(actor):
            return False
        binding=app.unseal(actor,'channel:'+room,row[0])
        return (binding.get('state')=='joined' and binding.get('owner')==owner
                and binding.get('user_id')==robot)
    with app.database() as c:
        if not allowed(c):
            return
        c.execute('CREATE TABLE IF NOT EXISTS personal_channel_simulations(actor TEXT,id TEXT,state TEXT,created REAL,document TEXT,PRIMARY KEY(actor,id))')
        if c.execute('SELECT 1 FROM personal_channel_simulations WHERE actor=? AND id=?',(actor,ident)).fetchone():
            return
        if c.execute('SELECT COUNT(*) FROM personal_channel_simulations WHERE actor=? AND created>?',(actor,time.time()-60)).fetchone()[0]>=3:
            return
        c.execute('INSERT INTO personal_channel_simulations VALUES(?,?,?,?,?)',
                  (actor,ident,'unconfirmed',time.time(),app.seal(actor,'simulation:'+ident,{'source':event['event_id']})))
    # A timeout or worker crash leaves an unconfirmed receipt. Never replay.
    receipt=simulate(content['plan'])
    recheck()
    with app.database() as c:
        if not allowed(c):
            return
        state='verified_simulation' if receipt.get('verified') is True else 'blocked'
        doc=dict(simulation=True,source=event['event_id'],scope=scope,receipt=receipt)
        c.execute("UPDATE personal_channel_simulations SET state=?,document=? WHERE actor=? AND id=? AND state='unconfirmed'",
                  (state,app.seal(actor,'simulation:'+ident,doc),actor,ident))
        return state
