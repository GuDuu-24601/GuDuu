# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Independent, opt-in node monitoring with durable incidents and notification receipts.

The database probe only SELECTs aggregate operational metadata. Neither monitor nor
watchdog can revoke a session, rotate a key, or acquire a user's token. SMTP belongs
to the edition adapter; an accepted submission is not proof of inbox delivery.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from guduu_editions.files import read_operator_file
from sqlalchemy import create_engine, func, select

from .federation import verified_signing_keys
from .revocation_worker import health
from .session_revocation import inbox, outbox, trust_jobs

ENV = 'GUDUU_NODE_MONITOR_CONFIG'
CHECKS = {'database', 'worker', 'backlog', 'monitor-heartbeat', 'watchdog-heartbeat'}


def private_directory(directory):
    path = Path(directory)
    info = path.lstat()
    if (not path.is_absolute() or not stat.S_ISDIR(info.st_mode) or
            info.st_mode & 0o077 or info.st_uid != os.geteuid()):
        raise ValueError('Monitor state requires an owner-only directory')
    return path


@dataclass(frozen=True)
class SigningProbe:
    id: str
    issuer: str
    public_key: RSAPublicKey
    rotation_seconds: int


def load_config(path):
    config = json.loads(read_operator_file(path))
    required = {'node', 'directory', 'database_url_path', 'smtp_config_path', 'recipient', 'signing'}
    optional = {'interval', 'failure_seconds', 'recovery_seconds', 'backlog_seconds', 'backlog_count'}
    if not isinstance(config, dict) or set(config) - required - optional or not required <= set(config):
        raise ValueError('Invalid monitor configuration')
    if not isinstance(config['node'], str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', config['node']):
        raise ValueError('Invalid node label')
    private_directory(config['directory'])
    for key in ('database_url_path', 'smtp_config_path'):
        if not isinstance(config[key], str) or not Path(config[key]).is_absolute():
            raise ValueError('Monitor configuration paths must be absolute')
    for name, default, minimum, maximum in (
        ('interval', 15, 5, 60), ('failure_seconds', 60, 30, 3600),
        ('recovery_seconds', 30, 15, 600), ('backlog_seconds', 180, 60, 86400),
        ('backlog_count', 20, 1, 10000),
    ):
        value = config.setdefault(name, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError('Invalid monitor threshold')
    if (not isinstance(config['recipient'], str) or not re.fullmatch(r'[^@\s<>]{1,64}@[^@\s<>]+\.[^@\s<>]+', config['recipient']) or
            any(c in config['recipient'] for c in ',;()[]\\"')):
        raise ValueError('Explicit notification recipient required')
    if not isinstance(config['signing'], list) or not 1 <= len(config['signing']) <= 4:
        raise ValueError('One to four explicitly pinned signing probes required')
    probes = []
    for item in config['signing']:
        if not isinstance(item, dict) or set(item) != {'id', 'issuer', 'public_key_path', 'rotation_seconds'}:
            raise ValueError('Invalid signing probe')
        if not isinstance(item['id'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', item['id']):
            raise ValueError('Invalid signing probe identifier')
        origin = urlsplit(item['issuer'])
        if (origin.scheme != 'https' or not origin.hostname or origin.username or origin.password or
                origin.path or origin.query or origin.fragment):
            raise ValueError('Signing probes require fixed HTTPS origins')
        key = load_pem_public_key(read_operator_file(item['public_key_path']))
        interval = item['rotation_seconds']
        if not isinstance(key, RSAPublicKey) or key.key_size < 2048 or type(interval) is not int or not 3600 <= interval <= 2592000:
            raise ValueError('Invalid pinned signing root or rotation interval')
        probes.append(SigningProbe(item['id'], item['issuer'], key, interval))
    if len({p.id for p in probes}) != len(probes):
        raise ValueError('Duplicate signing probe')
    config['signing'] = probes
    return config


class MonitorStore:
    def __init__(self, directory, node):
        self.directory, self.node = private_directory(directory), node
        self.path = self.directory / 'monitor.sqlite3'

    @contextmanager
    def connection(self, *, readonly=False):
        if self.path.exists() or self.path.is_symlink():
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
                raise ValueError('Unsafe monitor state file')
        elif not readonly:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        mode = 'ro' if readonly else 'rw'
        conn = sqlite3.connect(self.path.as_uri() + '?mode=' + mode, uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            if readonly:
                conn.execute('PRAGMA query_only=ON')
            else:
                conn.execute('PRAGMA synchronous=FULL')
                conn.execute('BEGIN IMMEDIATE')
            yield conn
            if not readonly:
                conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def install(self):
        with self.connection() as conn:
            for statement in (
                'CREATE TABLE IF NOT EXISTS identity (node TEXT PRIMARY KEY)',
                'CREATE TABLE IF NOT EXISTS heartbeat (role TEXT PRIMARY KEY, seen INTEGER NOT NULL)',
                '''CREATE TABLE IF NOT EXISTS checks (
                    name TEXT PRIMARY KEY, bad_since INTEGER, good_since INTEGER,
                    observed INTEGER NOT NULL, healthy INTEGER NOT NULL, incident TEXT)''',
                '''CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, opened INTEGER NOT NULL, closed INTEGER)''',
                '''CREATE TABLE IF NOT EXISTS notices (
                    id TEXT PRIMARY KEY, incident TEXT NOT NULL, phase TEXT NOT NULL,
                    state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_try INTEGER NOT NULL,
                    occurred INTEGER NOT NULL, UNIQUE(incident, phase))''',
                'CREATE TABLE IF NOT EXISTS keys (name TEXT PRIMARY KEY, kid TEXT NOT NULL, since INTEGER NOT NULL)',
            ):
                conn.execute(statement)
            row = conn.execute('SELECT node FROM identity').fetchone()
            if row and row['node'] != self.node:
                raise ValueError('Monitor state belongs to another node')
            conn.execute('INSERT OR IGNORE INTO identity VALUES (?)', (self.node,))

    @contextmanager
    def singleton(self, role):
        if role not in ('monitor', 'watchdog'):
            raise ValueError('Invalid monitor role')
        fd = os.open(self.directory / (role + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
                raise ValueError('Unsafe monitor lock')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Only this role owns these messages; a previous process may have died after DATA.
            with self.connection() as conn:
                conn.execute('''UPDATE notices SET state='unknown' WHERE state='sending' AND incident IN
                    (SELECT id FROM incidents WHERE (name='monitor-heartbeat')=?)''', (int(role == 'watchdog'),))
            yield
        finally:
            os.close(fd)

    def beat(self, role, now):
        with self.connection() as conn:
            conn.execute('INSERT INTO heartbeat VALUES (?,?) ON CONFLICT(role) DO UPDATE SET seen=excluded.seen', (role, now))

    def recent(self, role, now, maximum=180):
        with self.connection(readonly=True) as conn:
            row = conn.execute('SELECT seen FROM heartbeat WHERE role=?', (role,)).fetchone()
            return bool(row and 0 <= now - row['seen'] <= maximum)

    def signing_fresh(self, name, kid, now, interval):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM keys WHERE name=?', (name,)).fetchone()
            if row is None or row['kid'] != kid:
                conn.execute('INSERT OR REPLACE INTO keys VALUES (?,?,?)', (name, kid, now))
                return True
            # First observation is a conservative lower bound for this key's lifetime.
            return 0 <= now - row['since'] <= interval + 660

    def observe(self, name, healthy, now, failure_seconds, recovery_seconds):
        if name not in CHECKS and not re.fullmatch(r'signing:[a-z][a-z0-9-]{0,31}', name):
            raise ValueError('Unknown monitor check')
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM checks WHERE name=?', (name,)).fetchone()
            bad, good, incident = (row['bad_since'], row['good_since'], row['incident']) if row else (None, None, None)
            # A gap or backwards clock never counts as consecutive healthy/unhealthy evidence.
            if row and not 0 <= now - row['observed'] <= 180:
                bad = good = None
            if healthy:
                bad = None
                good = now if good is None else good
                if incident and now - good >= recovery_seconds:
                    conn.execute('UPDATE incidents SET closed=? WHERE id=?', (now, incident))
                    self._notice(conn, incident, 'recovery', now)
                    incident = None
            else:
                good = None
                bad = now if bad is None else bad
                if incident is None and now - bad >= failure_seconds:
                    incident = secrets.token_hex(16)
                    conn.execute('INSERT INTO incidents VALUES (?,?,?,NULL)', (incident, name, now))
                    self._notice(conn, incident, 'alert', now)
            conn.execute('INSERT OR REPLACE INTO checks VALUES (?,?,?,?,?,?)',
                         (name, bad, good, now, int(healthy), incident))

    @staticmethod
    def _notice(conn, incident, phase, now):
        conn.execute('INSERT INTO notices (id,incident,phase,state,next_try,occurred) VALUES (?,?,?,\'pending\',?,?)',
                     (secrets.token_hex(16), incident, phase, now, now))

    def deliver(self, sender, now, role):
        # One bounded batch per tick, with durable intent before any external submission.
        with self.connection() as conn:
            rows = conn.execute('''SELECT n.*, i.name FROM notices n JOIN incidents i ON i.id=n.incident
                WHERE n.state IN ('pending','failed') AND n.attempts<3 AND n.next_try<=?
                AND (i.closed IS NULL OR n.phase='recovery')
                AND (i.name='monitor-heartbeat')=? ORDER BY n.occurred, n.phase LIMIT 2''',
                (now, int(role == 'watchdog'))).fetchall()
        for row in rows:
            with self.connection() as conn:
                if row['phase'] == 'recovery':
                    prior = conn.execute("SELECT state FROM notices WHERE incident=? AND phase='alert'", (row['incident'],)).fetchone()
                    if prior['state'] != 'accepted':
                        # Do not issue an unexplained recovery or retry an alert after recovery.
                        conn.execute("UPDATE notices SET state='suppressed' WHERE id=?", (row['id'],))
                        conn.execute("UPDATE notices SET state='suppressed' WHERE incident=? AND phase='alert' AND state='pending'", (row['incident'],))
                        continue
                changed = conn.execute("UPDATE notices SET state='sending', attempts=attempts+1 WHERE id=? AND state IN ('pending','failed') AND attempts=?",
                                       (row['id'], row['attempts'])).rowcount
                if not changed:
                    continue
            try:
                result = sender(row['id'], self.node, row['name'], row['phase'], row['occurred'])
                state = result if result in ('accepted', 'failed', 'unknown') else 'unknown'
            except Exception:
                state = 'unknown'  # Never persist exception text (may contain credentials).
            with self.connection() as conn:
                conn.execute('UPDATE notices SET state=?,next_try=? WHERE id=?',
                             (state, now + 60 * 2 ** row['attempts'], row['id']))

    def summary(self, now):
        with self.connection(readonly=True) as conn:
            return {
                'attention': conn.execute("SELECT COUNT(*) FROM notices WHERE state IN ('failed','unknown')").fetchone()[0],
                'heartbeats': [{**dict(r), 'recent': 0 <= now - r['seen'] <= 180} for r in conn.execute('SELECT * FROM heartbeat')],
                'checks': [{**dict(r), 'fresh': 0 <= now - r['observed'] <= 180} for r in conn.execute('SELECT name,observed,healthy,incident FROM checks ORDER BY name')],
                'notices': [dict(r) for r in conn.execute('''SELECT n.id,i.name,n.phase,n.state,n.attempts,n.occurred
                    FROM notices n JOIN incidents i ON i.id=n.incident ORDER BY n.occurred DESC,n.id LIMIT 30''')],
            }

    def prune(self, now):
        with self.connection() as conn:
            # Keep all unresolved incidents and failed/unknown submission evidence.
            conn.execute('''DELETE FROM notices WHERE incident IN (SELECT id FROM incidents WHERE closed<?)
                AND incident NOT IN (SELECT incident FROM notices WHERE state NOT IN ('accepted','suppressed'))''', (now - 30 * 86400,))
            conn.execute('DELETE FROM incidents WHERE closed<? AND id NOT IN (SELECT incident FROM notices)', (now - 30 * 86400,))


def database_probe(engine, now, backlog_seconds, backlog_count):
    with engine.connect() as conn:
        seen = conn.execute(select(health.c.seen).where(health.c.name == 'worker')).scalar_one_or_none()
        counts, oldest = [], []
        for table, predicate, timestamp in (
            (inbox, inbox.c.downstream != 'completed', inbox.c.cutoff),
            (outbox, outbox.c.state != 'completed', outbox.c.cutoff),
            (trust_jobs, trust_jobs.c.state == 'pending', trust_jobs.c.created_at),
        ):
            count, first = conn.execute(select(func.count(), func.min(timestamp)).where(predicate)).one()
            counts.append(count)
            if first is not None:
                oldest.append(first)
    return {'database': True, 'worker': seen is not None and 0 <= now - seen <= 60,
            'backlog': sum(counts) < backlog_count and all(0 <= now - first < backlog_seconds for first in oldest)}


def tick(store, config, engine, now):
    try:
        observations = database_probe(engine, now, config['backlog_seconds'], config['backlog_count'])
    except Exception:
        observations = {'database': False}  # Unobserved worker/queue must not recover.
    observations['watchdog-heartbeat'] = store.recent('watchdog', now)
    for probe in config['signing']:
        name = 'signing:' + probe.id
        try:
            key = verified_signing_keys(probe, now)[0]
            observations[name] = store.signing_fresh(name, key.thumbprint(), now, probe.rotation_seconds)
        except Exception:
            observations[name] = False
    for name, healthy in observations.items():
        store.observe(name, healthy, now, config['failure_seconds'], config['recovery_seconds'])


def operator_summary(directory, now):
    if directory is None:
        return None
    try:
        return MonitorStore(directory, '').summary(now)
    except Exception:
        return {'unavailable': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-state', action='store_true')
    parser.add_argument('--watchdog', action='store_true')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--status', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config(os.environ[ENV])
    store = MonitorStore(config['directory'], config['node'])
    if args.install_state:
        store.install()
        return
    role = 'watchdog' if args.watchdog else 'monitor'
    if args.check or args.status:
        if args.status:
            print(json.dumps(store.summary(int(time.time()))))
            return
        snapshot = store.summary(int(time.time()))
        unresolved_mail = snapshot['attention'] > 0
        raise SystemExit(0 if store.recent(role, int(time.time())) and not unresolved_mail else 1)
    # Edition composition is only at the entry point, never in the incident engine.
    from guduu_edition_global.node_alerts import SmtpNodeAlerts, AlertRejected
    from guduu_edition_global.smtp import SmtpConfig
    delivery = SmtpNodeAlerts(SmtpConfig.from_file(config['smtp_config_path']), config['recipient'])
    def sender(*notice):
        try:
            delivery.send(*notice)
            return 'accepted'
        except AlertRejected:
            return 'failed'
    engine = None
    if not args.watchdog:
        url = read_operator_file(config['database_url_path']).decode().strip()
        if not url.startswith('postgresql+psycopg://'):
            raise ValueError('Monitor requires a read-only PostgreSQL connection')
        engine = create_engine(url, pool_size=1, max_overflow=0, pool_pre_ping=True,
                               connect_args={'connect_timeout': 5, 'options': '-c default_transaction_read_only=on -c statement_timeout=5000'})
    with store.singleton(role):
        while True:
            now = int(time.time())
            if args.watchdog:
                store.observe('monitor-heartbeat', store.recent('monitor', now), now,
                              config['failure_seconds'], config['recovery_seconds'])
            else:
                tick(store, config, engine, now)
            store.deliver(sender, now, role)
            store.prune(now)
            store.beat(role, int(time.time()))
            time.sleep(config['interval'])


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # External exception strings can contain database credentials or server replies.
        print('Node monitor stopped; inspect private configuration and state.', flush=True)
        raise SystemExit(1) from None
