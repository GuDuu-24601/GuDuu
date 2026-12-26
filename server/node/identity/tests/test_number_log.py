# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import sqlite3

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from guduu_node_identity.number_log import verify
from guduu_node_identity.number_registry import GENESIS, NumberRegistry, canonical
from guduu_node_identity.number_service import create_app


@pytest.fixture
def ledger(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    key = Ed25519PrivateKey.generate().private_bytes_raw()
    public = Ed25519PrivateKey.from_private_bytes(key).public_key().public_bytes_raw().hex()
    return registry, key, public


def old_style_batch(registry, node, batch, count, key):
    """A batch issued before the log existed: issue, then remove its log entry."""
    registry.issue(node, batch, count, key)
    with sqlite3.connect(registry.path) as conn:
        conn.execute('DELETE FROM registry_log WHERE batch=?', (batch,))


def test_issues_are_logged_in_order_and_verify(ledger):
    registry, key, public = ledger
    registry.issue('app.example.com', 'app-01', 30, key)
    node_key = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
    registry.issue_block('home.example.com', node_key, 'r1', 0, 1_800_000_000, key)
    page = registry.log()
    assert [e['seq'] for e in page['entries']] == [1, 2]
    assert page['entries'][0]['prev'] == GENESIS and page['entries'][1]['prev'] == page['entries'][0]['hash']
    assert page['entries'][1]['at'] == 1_800_000_000
    assert page['head'] == {'seq': 2, 'hash': page['entries'][1]['hash'], 'nodes': 2, 'numbers': 50}
    assert verify(page['entries'], public) == {'entries': 2, 'nodes': 2, 'numbers': 50, 'head': page['head']['hash']}
    # Repeating a request adds nothing.
    registry.issue_block('home.example.com', node_key, 'r1', 0, 1_800_000_000, key)
    registry.issue('app.example.com', 'app-01', 30, key)
    assert registry.log()['head']['seq'] == 2


def test_earlier_batches_are_backfilled_oldest_first(ledger):
    registry, key, public = ledger
    old_style_batch(registry, 'staging.example.com', 'staging-01', 10, key)
    old_style_batch(registry, 'app.example.com', 'app-01', 5, key)
    assert registry.log()['entries'] == []
    assert registry.sync_log(key) == 2 and registry.sync_log(key) == 0
    entries = registry.log()['entries']
    assert [e['pool']['payload']['batch'] for e in entries] == ['staging-01', 'app-01']
    assert entries[0]['at'] is None
    # Deterministic signatures: the logged pool matches what the node installed.
    with sqlite3.connect(registry.path) as conn:
        stored = json.loads(conn.execute("SELECT payload FROM registry_batches WHERE id='staging-01'").fetchone()[0])
    assert entries[0]['pool']['payload'] == stored
    assert verify(entries, public)['numbers'] == 15


def test_the_log_holds_no_account_data(ledger):
    registry, key, public = ledger
    registry.register_legacy('app.example.com', [{'number': '844064617390', 'address': 'guduu1secretaddress'}])
    registry.issue('app.example.com', 'app-01', 5, key)
    text = json.dumps(registry.log())
    assert 'guduu1secretaddress' not in text and '844064617390' not in text


def test_changes_removals_and_reuse_are_caught(ledger):
    registry, key, public = ledger
    for batch in ('a', 'b', 'c'):
        registry.issue('app.example.com', batch, 5, key)
    entries = registry.log()['entries']
    changed = json.loads(json.dumps(entries)); changed[1]['pool']['payload']['numbers'][0] = '99998'
    with pytest.raises(ValueError, match='hash does not match'):
        verify(changed, public)
    with pytest.raises(ValueError, match='order'):
        verify([entries[0], entries[2]], public)
    with pytest.raises(ValueError, match='not signed'):
        verify(entries, Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex())
    # A rebuilt chain that hands out a number twice is caught even with valid signatures.
    from guduu_node_identity.number_registry import NumberRegistry as R
    forged = dict(entries[1]); forged.pop('hash')
    pool = R._sign({**entries[1]['pool']['payload'], 'numbers': [entries[0]['pool']['payload']['numbers'][0]]}, key)
    forged['pool'] = pool
    import hashlib
    forged['hash'] = hashlib.sha256(canonical(forged)).hexdigest()
    with pytest.raises(ValueError, match='already given'):
        verify([entries[0], forged], public)


def test_log_endpoint_pages(ledger):
    registry, key, public = ledger
    for batch in ('a', 'b', 'c'):
        registry.issue('app.example.com', batch, 2, key)
    client = create_app(registry, key, node_key=lambda node: set()).test_client()
    first = client.get('/numbers/v1/log?limit=2').get_json()
    rest = client.get('/numbers/v1/log?after=2').get_json()
    assert [e['seq'] for e in first['entries']] == [1, 2] and [e['seq'] for e in rest['entries']] == [3]
    assert first['head']['seq'] == 3
    assert verify(first['entries'] + rest['entries'], public)['entries'] == 3
    for bad in ('?limit=0', '?limit=101', '?after=-1', '?after=x'):
        assert client.get('/numbers/v1/log' + bad).status_code == 400


class _Trickle:
    """A response whose read() hands back a few bytes at a time, as real sockets can."""
    def __init__(self, body, length=None, step=7):
        self.body, self.step = body, step
        self.headers = {} if length is None else {'Content-Length': str(length)}

    def read(self, amount):
        part, self.body = self.body[:min(amount, self.step)], self.body[min(amount, self.step):]
        return part


def test_whole_answers_are_read_even_when_they_arrive_in_pieces():
    from guduu_node_identity.number_log import read_all
    body = b'{"entries": [], "head": {"seq": 0}}'
    assert read_all(_Trickle(body, len(body)), 1000) == body
    assert read_all(_Trickle(body), 1000) == body
    with pytest.raises(ValueError, match='cut short'):
        read_all(_Trickle(body[:-5], len(body)), 1000)
    with pytest.raises(ValueError, match='too large'):
        read_all(_Trickle(body), 10)


def test_a_broken_page_is_fetched_again():
    from unittest.mock import patch
    from guduu_node_identity import number_log
    body = b'{"entries": [], "head": {"seq": 0}}'
    replies = [_Trickle(body[:-5], len(body)), _Trickle(body, len(body))]

    class Opened:
        def __init__(self, reply): self.reply = reply
        def __enter__(self): return self.reply
        def __exit__(self, *exc): return False

    with patch('urllib.request.urlopen', lambda request, timeout: Opened(replies.pop(0))):
        assert number_log.download('https://numbers.example.com') == ([], {'seq': 0})
    assert not replies
