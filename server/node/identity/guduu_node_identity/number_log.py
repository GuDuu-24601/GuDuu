# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Check GuDuu's public number log: anyone can run this against the live service.

    python -m guduu_node_identity.number_log https://numbers.guduu.co --authority <key>

It downloads every entry and checks that each one is signed by the authority key, that
each entry names the hash of the one before it (so no entry can be changed or removed
later without it showing), and that no number was ever given to two batches. Pin the
authority key you trust; the service's own answer is only compared against it.
"""
import argparse
import base64
import hashlib
import http.client
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .number_registry import GENESIS, canonical


def verify(entries, authority):
    """Check a complete log from the first entry; returns totals or raises ValueError.

    Version 1 entries give numbers to a node. Version 2 entries record numbers a node gave
    back: each must be held by that node, and it may only be given again after `until`."""
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(authority))
    prev, held, waiting = GENESIS, {}, {}
    for index, item in enumerate(entries, 1):
        item = dict(item)
        digest = item.pop('hash', None)
        field = {1: 'pool', 2: 'returned'}.get(item.get('version'))
        if field is None or set(item) != {'version', 'seq', 'at', 'prev', field} or item['seq'] != index:
            raise ValueError('entry %d: unexpected layout or order' % index)
        if item['prev'] != prev:
            raise ValueError('entry %d: does not follow the previous entry' % index)
        if hashlib.sha256(canonical(item)).hexdigest() != digest:
            raise ValueError('entry %d: hash does not match its content' % index)
        signed = item[field]
        try:
            key.verify(base64.b64decode(signed['signature'], validate=True), canonical(signed['payload']))
        except (InvalidSignature, KeyError, ValueError, TypeError):
            raise ValueError('entry %d: not signed by the authority' % index) from None
        payload = signed['payload']
        if field == 'returned':
            if payload.get('kind') != 'return' or not isinstance(payload.get('until'), int):
                raise ValueError('entry %d: unexpected layout or order' % index)
            for number in payload['numbers']:
                if held.get(number, (None,))[0] != payload['node']:
                    raise ValueError('entry %d: number %s was not held by %s' % (index, number, payload['node']))
                del held[number]
                waiting[number] = payload['until']
        else:
            if payload.get('kind') is not None:
                raise ValueError('entry %d: unexpected layout or order' % index)
            for number in payload['numbers']:
                if number in held:
                    raise ValueError('entry %d: number %s was already given in entry %d' % (index, number, held[number][1]))
                if number in waiting and (item['at'] is None or item['at'] < waiting[number]):
                    raise ValueError('entry %d: number %s was given again before its 90 days' % (index, number))
                waiting.pop(number, None)
                held[number] = (payload['node'], index)
        prev = digest
    return {'entries': len(entries), 'nodes': len({node for node, _ in held.values()}), 'numbers': len(held), 'head': prev}


def read_all(response, limit):
    """Read a whole HTTP body. One read() can return only part of it without any error."""
    parts, size = [], 0
    while size <= limit:
        part = response.read(limit + 1 - size)
        if not part:
            break
        parts.append(part)
        size += len(part)
    if size > limit:
        raise ValueError('answer too large')
    expected = (getattr(response, 'headers', None) or {}).get('Content-Length')
    if expected is not None and expected.isdigit() and int(expected) != size:
        raise ValueError('answer cut short')
    return b''.join(parts)


def fetch_page(query, timeout, attempts=3):
    """Fetch one log page, trying again when the connection breaks off partway."""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(query, headers={'User-Agent': 'GuDuu-number-log'}),
                                        timeout=timeout) as response:
                return json.loads(read_all(response, 20_000_000))
        except (OSError, ValueError, http.client.HTTPException) as err:
            if isinstance(err, urllib.error.HTTPError) or attempt == attempts - 1:
                raise


def download(service, timeout=20):
    entries, after = [], 0
    while True:
        query = service.rstrip('/') + '/numbers/v1/log?' + urllib.parse.urlencode({'after': after, 'limit': 100})
        page = fetch_page(query, timeout)
        entries += page['entries']
        if not page['entries']:
            return entries, page['head']
        after = page['entries'][-1]['seq']


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check GuDuu\'s public number log')
    parser.add_argument('service')
    parser.add_argument('--authority', required=True, help='The 64-character key you trust')
    args = parser.parse_args(argv)
    entries, head = download(args.service)
    try:
        result = verify(entries, args.authority)
    except ValueError as error:
        print('FAILED:', error)
        return 1
    if result['head'] != head['hash'] or result['entries'] != head['seq']:
        print('FAILED: the service reports another head than the entries it served')
        return 1
    print('OK: %(entries)d entries, %(nodes)d servers, %(numbers)d numbers, head %(head)s' % result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
