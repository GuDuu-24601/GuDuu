# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu's number service: self-hosted nodes ask it for signed blocks of GuDuu numbers.

A node signs its request with its own key and proves it controls its name by serving
the same key at https://<node>/.well-known/guduu/number-key or, when only a private
network reaches it, by a DNS TXT record _guduu-number-key.<node> "guduu-number-key=<key>".
Requests carry only the node name, its key and how many numbers it has used:
never who registered. Blocks are installed on the node with number_pool.
"""
import base64
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from flask import Flask, jsonify, request

from . import number_orders
from .number_log import read_all
from .number_registry import NumberRegistry, canonical

KEY_PATH = '/.well-known/guduu/number-key'
TXT_PREFIX = '_guduu-number-key.'
TXT_VALUE = re.compile(r'guduu-number-key=([0-9a-f]{64})')
# Two independent public resolvers over HTTPS; a TXT proof counts only when both agree.
RESOLVERS = ('https://cloudflare-dns.com/dns-query', 'https://dns.google/resolve')
MAX_SKEW = 300
_HOST = re.compile(r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}')
_REQUEST = re.compile(r'[A-Za-z0-9_-]{1,64}')
STATUS = {'INVALID_REQUEST': 400, 'BAD_SIGNATURE': 401, 'STALE_REQUEST': 401, 'NODE_KEY_UNVERIFIED': 403,
          'KEY_CHANGED': 409, 'BATCH_CONFLICT': 409, 'NOT_YET_NEEDED': 429, 'DAILY_LIMIT': 429,
          'NUMBER_POOL_EXHAUSTED': 503, 'NODE_NOT_ENROLLED': 403, 'ORDER_NOT_FOUND': 404, 'ORDER_CLOSED': 409,
          'ORDER_CHANGED': 409, 'NUMBER_ALREADY_GIVEN': 409, 'NUMBER_NOT_KEPT': 409, 'ALREADY_RETURNED': 409}


def valid_node(name):
    return isinstance(name, str) and _HOST.fullmatch(name) is not None


def fetch_node_key(node, timeout=5):
    """The key a node serves over publicly trusted HTTPS, connecting only to public addresses."""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(node, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise ValueError('NODE_KEY_UNVERIFIED') from None
    public = [a for a in addresses if ipaddress.ip_address(a.split('%')[0]).is_global]
    if not public or len(public) != len(addresses):
        raise ValueError('NODE_KEY_UNVERIFIED')
    context = ssl.create_default_context()

    class Pinned(http.client.HTTPSConnection):
        def connect(self):
            raw = socket.create_connection((public[0], 443), timeout)
            self.sock = context.wrap_socket(raw, server_hostname=node)

    connection = Pinned(node, 443, timeout=timeout, context=context)
    try:
        connection.request('GET', KEY_PATH, headers={'Accept': 'application/json', 'User-Agent': 'GuDuu-number-service'})
        response = connection.getresponse()
        body = response.read(4097)
        if response.status != 200 or len(body) > 4096:
            raise ValueError('NODE_KEY_UNVERIFIED')
        key = json.loads(body).get('key')
    except (OSError, ssl.SSLError, http.client.HTTPException, json.JSONDecodeError, AttributeError):
        raise ValueError('NODE_KEY_UNVERIFIED') from None
    finally:
        connection.close()
    if not isinstance(key, str) or len(key) != 64:
        raise ValueError('NODE_KEY_UNVERIFIED')
    return key.lower()


def txt_keys(node, resolvers=RESOLVERS, timeout=5):
    """Keys published in the node's TXT record, as every resolver sees them."""
    import urllib.parse
    import urllib.request
    found = None
    for resolver in resolvers:
        query = resolver + '?' + urllib.parse.urlencode({'name': TXT_PREFIX + node, 'type': 'TXT'})
        call = urllib.request.Request(query, headers={'Accept': 'application/dns-json', 'User-Agent': 'GuDuu-number-service'})
        try:
            with urllib.request.urlopen(call, timeout=timeout) as response:
                answer = json.loads(response.read(65536))
            keys = {match[1] for record in answer.get('Answer') or () if record.get('type') == 16
                    for match in [TXT_VALUE.fullmatch(str(record.get('data', '')).replace('"', '').strip())] if match}
        except (OSError, ValueError, AttributeError):
            return set()
        found = keys if found is None else found & keys
    return found or set()


def node_keys(node):
    """The keys the node proves it holds: the one served over HTTPS, otherwise its TXT record."""
    try:
        return {fetch_node_key(node)}
    except ValueError:
        return txt_keys(node)


def signed_request(private_key, node, request_id, used, now):
    """What a node sends; private_key is its raw Ed25519 key."""
    key = Ed25519PrivateKey.from_private_bytes(private_key)
    payload = {'version': 1, 'node': node, 'key': key.public_key().public_bytes_raw().hex(),
               'request': request_id, 'used': used, 'time': int(now)}
    return {'payload': payload, 'signature': base64.b64encode(key.sign(canonical(payload))).decode()}


def check_request(envelope, now):
    if not isinstance(envelope, dict) or set(envelope) != {'payload', 'signature'} or not isinstance(envelope['payload'], dict):
        raise ValueError('INVALID_REQUEST')
    payload = envelope['payload']
    if (set(payload) != {'version', 'node', 'key', 'request', 'used', 'time'} or payload['version'] != 1
            or not valid_node(payload['node']) or not isinstance(payload['key'], str)
            or re.fullmatch(r'[0-9a-f]{64}', payload['key']) is None
            or not isinstance(payload['request'], str) or _REQUEST.fullmatch(payload['request']) is None
            or type(payload['used']) is not int or payload['used'] < 0 or type(payload['time']) is not int
            or not isinstance(envelope['signature'], str)):
        raise ValueError('INVALID_REQUEST')
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(payload['key'])).verify(
            base64.b64decode(envelope['signature'], validate=True), canonical(payload))
    except (InvalidSignature, ValueError):
        raise ValueError('BAD_SIGNATURE') from None
    if abs(now - payload['time']) > MAX_SKEW:
        raise ValueError('STALE_REQUEST')
    return payload


def create_app(registry, private_key, *, node_key=node_keys, clock=time.time):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 4096
    public = Ed25519PrivateKey.from_private_bytes(private_key).public_key().public_bytes_raw().hex()

    @app.after_request
    def no_store(response):
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/numbers/v1/authority')
    def authority():
        return jsonify(key=public)

    @app.get('/numbers/v1/log')
    def log():
        # Public: which node holds which numbers, signed and hash-chained; no account data.
        try:
            after = int(request.args.get('after', '0'))
            limit = int(request.args.get('limit', '100'))
        except ValueError:
            return jsonify(error='INVALID_REQUEST'), 400
        if after < 0 or not 1 <= limit <= 100:
            return jsonify(error='INVALID_REQUEST'), 400
        return jsonify(registry.log(after, limit))

    @app.post('/numbers/v1/blocks')
    def block():
        now = int(clock())
        try:
            payload = check_request(request.get_json(silent=True), now)
            if payload['key'] not in node_key(payload['node']):
                raise ValueError('NODE_KEY_UNVERIFIED')
            pool = registry.issue_block(payload['node'], payload['key'], payload['request'], payload['used'], now, private_key)
        except ValueError as exc:
            code = str(exc) if str(exc) in STATUS else 'INVALID_REQUEST'
            return jsonify(error=code), STATUS[code]
        return jsonify(pool=pool, authority=public)

    def answer(run):
        try:
            return jsonify(run())
        except ValueError as exc:
            code = str(exc) if str(exc) in STATUS else 'INVALID_REQUEST'
            return jsonify(error=code), STATUS[code]

    @app.post('/numbers/v1/orders')
    def orders():
        # A server collects its adjustment orders with the key it enrolled with. Collecting
        # never applies anything; its administrator decides (number_orders).
        def run():
            payload = check_request(request.get_json(silent=True), int(clock()))
            return {**number_orders.for_node(registry, payload['node'], payload['key'], private_key, int(clock())),
                    'authority': public}
        return answer(run)

    @app.post('/numbers/v1/receipts')
    def receipts():
        return answer(lambda: number_orders.apply_receipt(registry, request.get_json(silent=True), private_key,
                                                          'node', int(clock())))

    return app


def app_from_env():
    """GUDUU_NUMBER_REGISTRY and GUDUU_NUMBER_KEY: the ledger and the authority key file,
    both kept in private backup storage (see number_admin initialize)."""
    registry = NumberRegistry(os.environ['GUDUU_NUMBER_REGISTRY'])
    registry.install()
    key = Path(os.environ['GUDUU_NUMBER_KEY']).read_bytes()
    # Batches issued before the log existed are added to it, oldest first.
    registry.sync_log(key)
    return create_app(registry, key)


def post(service, path, body, timeout=20):
    """Node side: one JSON call to GuDuu's number service; a refusal raises its error code."""
    import urllib.error
    import urllib.request
    # A named User-Agent: Cloudflare in front of the service refuses Python's default one (error 1010).
    call = urllib.request.Request(service.rstrip('/') + path, data=json.dumps(body).encode(), method='POST',
                                  headers={'Content-Type': 'application/json', 'User-Agent': 'GuDuu-numbers'})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return json.loads(read_all(response, 2_000_000))
    except urllib.error.HTTPError as err:
        try:
            code = json.loads(err.read(4096)).get('error')
        except (ValueError, AttributeError):
            code = None
        raise ValueError(code if isinstance(code, str) else 'SERVICE_ERROR') from None


def request_block(service, private_key, node, used, request_id=None, now=None, timeout=20):
    """Node side: ask the service for the next block; returns the signed pool."""
    return post(service, '/numbers/v1/blocks', signed_request(private_key, node, request_id or secrets.token_urlsafe(16), used,
                                                               time.time() if now is None else now), timeout)


def request_orders(service, private_key, node, now=None, timeout=20):
    """Node side: collect this server's adjustment orders and accepted gifts (number_inbox)."""
    return post(service, '/numbers/v1/orders', signed_request(private_key, node, secrets.token_urlsafe(16), 0,
                                                               time.time() if now is None else now), timeout)


def send_receipt(service, receipt, timeout=20):
    return post(service, '/numbers/v1/receipts', receipt, timeout)
