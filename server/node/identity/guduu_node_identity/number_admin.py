# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit operator CLI; registry and key paths must live in private backup storage."""
import argparse
import json
import os
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from .number_registry import NumberRegistry


# A refusal is printed as one line with what to check, not as a traceback.
HINTS = {
    'ACCOUNT_NOT_FOUND': 'no account has that --address on this server',
    'NUMBER_NOT_IN_POOL': 'that number is not in this server\'s pool; install its signed batch with --input',
    'NUMBER_TAKEN': 'another account already has that number',
    'NUMBER_FROZEN': 'that number was taken off an account less than 90 days ago',
    'REASON_REQUIRED': 'give --reason',
}


def main(argv=None):
    try:
        run(argv)
    except ValueError as error:
        hint = HINTS.get(str(error))
        print('Refused: %s%s' % (error, ' (%s)' % hint if hint else ''), file=sys.stderr)
        return 1
    return 0


def run(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['initialize','legacy','issue','import','give','rebind'])
    parser.add_argument('--registry'); parser.add_argument('--key'); parser.add_argument('--node')
    parser.add_argument('--input'); parser.add_argument('--output'); parser.add_argument('--batch')
    parser.add_argument('--count',type=int,default=1000)
    parser.add_argument('--numbers', help='give: comma-separated numbers kept in the ledger')
    parser.add_argument('--address'); parser.add_argument('--number'); parser.add_argument('--reason')
    args = parser.parse_args(argv)
    if args.action == 'rebind':
        # Run on the node: optionally install the signed batch that holds the number, then
        # move the account to it. The old number is frozen for 90 days.
        from .serve import load_config,engine_from_config
        from .number_pool import install_pool,rebind
        config = load_config(os.environ['GUDUU_IDENTITY_CONFIG'])
        engine = engine_from_config(config)
        if args.input:
            install_pool(engine, json.loads(Path(args.input).read_text()), config['server_name'], bytes.fromhex(Path(args.key).read_text().strip()))
        old = rebind(engine, args.address, args.number, args.reason or '')
        print('Number changed from %s to %s' % (old, args.number))
    elif args.action == 'import':
        from .serve import load_config,engine_from_config
        from .number_pool import install_pool
        config = load_config(os.environ['GUDUU_IDENTITY_CONFIG'])
        install_pool(engine_from_config(config), json.loads(Path(args.input).read_text()),config['server_name'],bytes.fromhex(Path(args.key).read_text().strip()))
    else:
        registry = NumberRegistry(args.registry)
        if args.action == 'initialize':
            keypath = Path(args.key)
            # Never silently replace the authority key.
            if keypath.exists() != Path(args.registry).exists():
                raise ValueError('INCOMPLETE_AUTHORITY_RESTORE')
            if not keypath.exists():
                key = Ed25519PrivateKey.generate()
                with keypath.open('xb') as out: out.write(key.private_bytes_raw())
            key = Ed25519PrivateKey.from_private_bytes(keypath.read_bytes())
            registry.install()
            Path(args.output).write_text(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex())
        elif args.action == 'legacy':
            data=json.loads(Path(args.input).read_text())
            if data['node'] != args.node: raise ValueError('NODE_MISMATCH')
            registry.register_legacy(args.node,data['rows'])
        elif args.action == 'give':
            numbers = [n.strip() for n in (args.numbers or '').split(',') if n.strip()]
            envelope=registry.give_kept(args.node,args.batch,numbers,Path(args.key).read_bytes())
            Path(args.output).write_text(json.dumps(envelope))
        elif args.action == 'issue':
            envelope=registry.issue(args.node,args.batch,args.count,Path(args.key).read_bytes())
            Path(args.output).write_text(json.dumps(envelope))
    print('Number ledger operation completed')

if __name__ == '__main__': sys.exit(main())
