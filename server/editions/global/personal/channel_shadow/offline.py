# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Root-launched offline report inside the development worker, emitting aggregates only."""
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from . import active, MODE
from .feedback import report


def snapshot():
    actor = os.environ['PERSONAL_STRIPE_SANDBOX_ACTORS']
    if not active(actor):
        raise ValueError('inactive')
    cipher = AESGCM(Path('/data/key').read_bytes())
    def decode(actor, key, blob):
        raw = base64.b64decode(blob,validate=True)
        return json.loads(cipher.decrypt(raw[:12],raw[12:],(actor+':'+key).encode()))
    def ro(name):
        c = sqlite3.connect('file:/data/'+name+'.sqlite3?mode=ro',uri=True,timeout=0.25)
        c.row_factory = sqlite3.Row
        c.execute('pragma query_only=on')
        return closing(c)
    since = max(int((MODE.parent/'since').read_text()),int(time.time())-7*86400)
    with ro('personal') as source, ro('subscriptions') as ledger:
        def versions():
            return [db.execute('pragma data_version').fetchone()[0] for db in (source,ledger)]
        before = versions()
        record = source.execute('SELECT document FROM accounts WHERE actor=?',(actor,)).fetchone()
        if not record or not decode(actor,'account',record[0]).get('enabled'):
            raise ValueError('account_disabled')
        result = report(actor,source,ledger,decode,since)
        if not active(actor) or versions()!=before:
            raise ValueError('changed')
        return result


if __name__ == '__main__':
    print(json.dumps(snapshot(),sort_keys=True))
