# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Monitoring never mutates revocation records; notification outcomes survive restart."""
import json
import os
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, insert, select, update

from guduu_node_identity.node_monitor import MonitorStore, database_probe, operator_summary, tick, load_config
from guduu_node_identity.revocation_worker import health
from guduu_node_identity.session_revocation import install_schema, inbox, outbox


@pytest.fixture
def store(tmp_path):
    tmp_path.chmod(0o700)
    os.umask(0o077)
    result = MonitorStore(str(tmp_path), 'test-node')
    result.install()
    return result


def observe(store, healthy, now, name='worker'):
    store.observe(name, healthy, now, 60, 30)


def states(store):
    return [(r['phase'], r['state']) for r in store.summary(2000)['notices']]


def open_incident(store, name='worker'):
    for now in (1000, 1030, 1060):
        observe(store, False, now, name)


def test_transient_failure_has_no_alert_or_recovery(store):
    observe(store, False, 1000)
    observe(store, True, 1010)
    observe(store, True, 1040)
    assert states(store) == []


def test_one_incident_survives_restart_and_flapping_with_one_recovery(store):
    calls = []
    sender = lambda *args: calls.append(args) or 'accepted'
    open_incident(store)
    store.deliver(sender, 1060, 'monitor')
    restarted = MonitorStore(str(store.directory), 'test-node')
    restarted.install()
    for now, healthy in ((1090, False), (1120, True), (1130, False), (1150, True), (1180, True), (1210, True)):
        observe(restarted, healthy, now)
        restarted.deliver(sender, now, 'monitor')
    assert [c[3] for c in calls] == ['alert', 'recovery']
    assert len({c[0] for c in calls}) == 2
    assert len(states(store)) == 2
    assert all(state == 'accepted' for _, state in states(store))


def test_confirmed_submission_failure_retries_bounded_with_same_id(store):
    calls = []
    open_incident(store)
    for now in (1060, 1070, 1120, 1240, 1480, 2000):
        store.deliver(lambda *args: calls.append(args) or 'failed', now, 'monitor')
    assert len(calls) == 3
    assert len({c[0] for c in calls}) == 1
    assert states(store) == [('alert', 'failed')]


def test_unknown_is_not_resent_and_recovery_not_misrepresented(store):
    calls = []
    open_incident(store)
    def unknown(*args):
        calls.append(args)
        raise RuntimeError('SECRET server response must never be saved')
    store.deliver(unknown, 1060, 'monitor')
    observe(store, True, 1090)
    observe(store, True, 1120)
    for now in (1120, 1500, 2000):
        store.deliver(unknown, now, 'monitor')
    assert len(calls) == 1
    assert set(states(store)) == {('alert', 'unknown'), ('recovery', 'suppressed')}
    assert b'SECRET' not in store.path.read_bytes()


def test_crash_after_submission_is_unknown_on_restart_and_roles_are_isolated(store):
    open_incident(store)
    open_incident(store, 'monitor-heartbeat')
    with store.connection() as conn:
        conn.execute("UPDATE notices SET state='sending'")
    with store.singleton('monitor'):
        with pytest.raises(BlockingIOError):
            with store.singleton('monitor'):
                pass
        with store.connection(readonly=True) as conn:
            assert sorted(r[0] for r in conn.execute('SELECT state FROM notices')) == ['sending', 'unknown']
    with store.singleton('watchdog'):
        assert all(state == 'unknown' for _, state in states(store))


def test_resolved_before_delivery_never_sends_stale_alert(store):
    open_incident(store)
    observe(store, True, 1090)
    observe(store, True, 1120)
    calls = []
    store.deliver(lambda *args: calls.append(args), 1120, 'monitor')
    assert not calls
    assert set(states(store)) == {('alert', 'suppressed'), ('recovery', 'suppressed')}


@pytest.mark.parametrize('next_time', [900, 2000])
def test_missing_samples_or_clock_reversal_do_not_prove_recovery(store, next_time):
    open_incident(store)
    observe(store, True, 1090)
    observe(store, True, next_time)
    assert len(states(store)) == 1


def test_watchdog_independently_detects_monitor_and_recovers(store):
    store.beat('monitor', 1000)
    assert store.recent('monitor', 1180)
    assert not store.recent('monitor', 1181)
    for now in (1200, 1230, 1260):
        observe(store, store.recent('monitor', now), now, 'monitor-heartbeat')
    calls = []
    sender = lambda *args: calls.append(args) or 'accepted'
    store.deliver(sender, 1260, 'monitor')
    assert not calls
    store.deliver(sender, 1260, 'watchdog')
    for now in (1290, 1320):
        store.beat('monitor', now)
        observe(store, store.recent('monitor', now), now, 'monitor-heartbeat')
    store.deliver(sender, 1320, 'watchdog')
    assert [c[3] for c in calls] == ['alert', 'recovery']


def test_stuck_key_detected_across_restart_and_new_key_recovers(store):
    assert store.signing_fresh('signing:self', 'key-a', 1000, 3600)
    restarted = MonitorStore(str(store.directory), 'test-node')
    assert not restarted.signing_fresh('signing:self', 'key-a', 5261, 3600)
    assert restarted.signing_fresh('signing:self', 'key-b', 5261, 3600)
    assert not restarted.signing_fresh('signing:self', 'key-b', 5260, 3600)


def test_state_protection_and_node_binding(store, tmp_path):
    with pytest.raises(ValueError):
        MonitorStore(str(tmp_path), 'different-node').install()
    store.path.chmod(0o644)
    assert operator_summary(str(tmp_path), 1000) == {'unavailable': True}
    store.path.chmod(0o600)
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        MonitorStore(str(tmp_path), 'test-node')
    assert operator_summary(None, 1000) is None


def test_symlink_state_is_rejected(store, tmp_path):
    target = tmp_path / 'other'
    store.path.rename(target)
    store.path.symlink_to(target)
    with pytest.raises(ValueError):
        store.summary(1000)


def test_queue_probe_counts_received_remote_and_old_low_volume_without_writes():
    engine = create_engine('sqlite://')
    install_schema(engine)
    with engine.begin() as conn:
        conn.execute(insert(health).values(name='worker', seen=1000))
        conn.execute(insert(outbox).values(id='x', address='not-a-user', destination='https://example.test',
                                          cutoff=900, disabled=False, state='received'))
    assert database_probe(engine, 1000, 180, 20) == {'database': True, 'worker': True, 'backlog': True}
    assert not database_probe(engine, 1080, 180, 20)['backlog']
    assert not database_probe(engine, 1000, 180, 1)['backlog']
    with engine.connect() as conn:
        assert conn.execute(select(outbox.c.state)).scalar_one() == 'received'
    engine.dispose()


def test_database_outage_cannot_recover_unobserved_worker(store):
    open_incident(store)
    config = {'backlog_seconds': 180, 'backlog_count': 20, 'signing': [], 'failure_seconds': 60, 'recovery_seconds': 30}
    with patch('guduu_node_identity.node_monitor.database_probe', side_effect=RuntimeError('secret')):
        tick(store, config, None, 1090)
        tick(store, config, None, 1150)
    with store.connection(readonly=True) as conn:
        assert conn.execute("SELECT incident FROM checks WHERE name='worker'").fetchone()[0]
        assert conn.execute("SELECT healthy FROM checks WHERE name='database'").fetchone()[0] == 0


def test_untrusted_signing_bundle_alert_and_verified_recovery(store):
    from types import SimpleNamespace
    probe = SimpleNamespace(id='peer', rotation_seconds=3600)
    config = {'backlog_seconds': 180, 'backlog_count': 20, 'signing': [probe], 'failure_seconds': 60, 'recovery_seconds': 30}
    with patch('guduu_node_identity.node_monitor.database_probe', return_value={'database': True}):
        with patch('guduu_node_identity.node_monitor.verified_signing_keys', side_effect=ValueError('untrusted')):
            tick(store, config, None, 1000)
            tick(store, config, None, 1060)
        store.deliver(lambda *args: 'accepted', 1060, 'monitor')
        with patch('guduu_node_identity.node_monitor.verified_signing_keys', return_value=[SimpleNamespace(thumbprint=lambda: 'new-key')]):
            tick(store, config, None, 1090)
            tick(store, config, None, 1120)
    store.deliver(lambda *args: 'accepted', 1120, 'monitor')
    assert set(states(store)) == {('alert', 'accepted'), ('recovery', 'accepted')}


def test_monitor_config_rejects_unpinned_origins_and_unknown_options(tmp_path):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = tmp_path / 'root.pem'
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    public.chmod(0o600)
    path = tmp_path / 'config.json'
    config = dict(node='test', directory=str(tmp_path), database_url_path='/secrets/db', smtp_config_path='/secrets/smtp',
                  recipient='ops@example.test', signing=[dict(id='self', issuer='https://node.example.test',
                  public_key_path=str(public), rotation_seconds=3600)])
    path.write_text(json.dumps(config)); path.chmod(0o600)
    assert load_config(str(path))['failure_seconds'] == 60
    for origin in ('http://example.test', 'https://x:y@example.test', 'https://example.test/keys', 'https://example.test#x'):
        config['signing'][0]['issuer'] = origin
        path.write_text(json.dumps(config))
        with pytest.raises(ValueError): load_config(str(path))
    config['signing'][0]['issuer'] = 'https://node.example.test'
    for change in ({'automatic_revoke': True}, {'failure_seconds': True}, {'recipient': 'x\nBcc:other@example.test'}):
        path.write_text(json.dumps({**config, **change}))
        with pytest.raises(ValueError): load_config(str(path))


def test_retention_preserves_failed_and_open_evidence(store):
    open_incident(store)
    observe(store, True, 1090); observe(store, True, 1120)
    with store.connection() as conn:
        conn.execute("UPDATE notices SET state='accepted'")
    open_incident(store, 'database')
    store.prune(1120 + 31 * 86400)
    assert len(states(store)) == 1


def test_web_only_monitor_setting_does_not_change_shared_worker_config(tmp_path):
    from guduu_node_identity.serve import app_from_env
    config = {'session_revocation': True}
    with patch.dict(os.environ, {'GUDUU_IDENTITY_CONFIG': '/private/identity.json', 'GUDUU_NODE_MONITOR_DIRECTORY': str(tmp_path)}):
        with patch('guduu_node_identity.serve.load_config', return_value=config), patch('guduu_node_identity.serve.build_app') as build:
            app_from_env()
            assert build.call_args.args[0]['node_monitor_directory'] == str(tmp_path)
    assert config == {'session_revocation': True}
    tmp_path.chmod(0o755)
    with patch.dict(os.environ, {'GUDUU_IDENTITY_CONFIG': '/private/identity.json', 'GUDUU_NODE_MONITOR_DIRECTORY': str(tmp_path)}):
        with patch('guduu_node_identity.serve.load_config', return_value=config):
            with pytest.raises(ValueError): app_from_env()
