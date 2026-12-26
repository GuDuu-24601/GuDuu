#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The coordination server for a private network of home servers (Headscale).

When the
internet cannot reach a home server, the owner's devices and invited friends join a
WireGuard network with NAT traversal. This service only introduces the devices. It
relays their end-to-end encrypted traffic itself (embedded DERP) only when no direct
path is found; Tailscale's public relays are not used. It never sees chat content.

    python3 distro/mesh-coordinator/coordinator.py --directory DIR --domain mesh.example.com --start
    python3 distro/mesh-coordinator/coordinator.py --directory DIR --key-for alice --key-file /abs/key
    python3 distro/mesh-coordinator/coordinator.py --directory DIR --approve REGISTRATION --user alice
    python3 distro/mesh-coordinator/coordinator.py --directory DIR --status

It needs a public address with TCP 80 and 443 (certificate and introductions) and UDP
3478 (finding each device's public address) open. Headscale is BSD-3-Clause.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

IMAGE = 'headscale/headscale:0.29.9@sha256:283bc78297214ae91da36c90ac0ee71c81a98afc2d47e0f4bd1eecde049ae1c8'
DOMAIN = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
USER = re.compile(r'[a-z0-9][a-z0-9._-]{0,62}')
REGISTRATION = re.compile(r'[A-Za-z0-9_-]{8,128}')


def domain_name(value):
    value = value.strip().lower().rstrip('.') if isinstance(value, str) else ''
    if not DOMAIN.fullmatch(value) or len(value) > 180 or not value.rsplit('.', 1)[-1][:1].isalpha():
        raise ValueError('Use the domain the coordination server is reached at, for example mesh.example.com')
    return value


def user_name(value):
    value = value.strip().lower() if isinstance(value, str) else ''
    if not USER.fullmatch(value):
        raise ValueError('Use a short name: lowercase letters, digits, dots, dashes or underscores')
    return value


def write(path, value, mode=0o600):
    data = value.encode() if isinstance(value, str) else value
    temporary = Path(str(path) + '.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(data)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def config(domain):
    """Headscale's settings (JSON is valid YAML). No phone-home, no Tailscale relays,
    no DNS changes on members' devices."""
    lib = '/var/lib/headscale'
    return {
        'server_url': 'https://' + domain, 'listen_addr': '0.0.0.0:443',
        'metrics_listen_addr': '127.0.0.1:9090', 'grpc_listen_addr': '127.0.0.1:50443', 'grpc_allow_insecure': False,
        'noise': {'private_key_path': lib + '/noise_private.key'},
        'prefixes': {'v4': '100.64.0.0/10', 'v6': 'fd7a:115c:a1e0::/48', 'allocation': 'sequential'},
        'derp': {'server': {'enabled': True, 'region_id': 999, 'region_code': 'guduu', 'region_name': 'GuDuu network relay',
                            'verify_clients': True, 'stun_listen_addr': '0.0.0.0:3478',
                            'private_key_path': lib + '/derp_server_private.key',
                            'automatically_add_embedded_derp_region': True},
                 'urls': [], 'paths': [], 'auto_update_enabled': False, 'update_frequency': '3h'},
        'disable_check_updates': True,
        'database': {'type': 'sqlite', 'sqlite': {'path': lib + '/db.sqlite', 'write_ahead_log': True}},
        'acme_url': 'https://acme-v02.api.letsencrypt.org/directory', 'acme_email': '',
        'tls_letsencrypt_hostname': domain, 'tls_letsencrypt_cache_dir': lib + '/cache',
        'tls_letsencrypt_challenge_type': 'HTTP-01', 'tls_letsencrypt_listen': ':http',
        'log': {'level': 'info', 'format': 'text'},
        'policy': {'mode': 'file', 'path': ''},
        'dns': {'magic_dns': False, 'base_domain': '', 'override_local_dns': False,
                'nameservers': {'global': [], 'split': {}}, 'search_domains': [], 'extra_records': []},
        'unix_socket': '/var/run/headscale/headscale.sock', 'unix_socket_permission': '0770',
        'logtail': {'enabled': False}, 'taildrop': {'enabled': False},
    }


def generate(directory, domain):
    state = Path(directory)
    if not state.is_absolute() or state.exists() or state.is_symlink() or any(c in str(state) for c in '\r\n$'):
        raise ValueError('Use a new absolute directory; existing installations are never overwritten')
    domain = domain_name(domain)
    state.mkdir(mode=0o700)
    for name in ('config', 'lib'):
        (state / name).mkdir(mode=0o700)
    write(state / 'config/config.yaml', json.dumps(config(domain), indent=2) + '\n')
    project = 'guduu-mesh-' + hashlib.sha256(str(state).encode()).hexdigest()[:12]
    # The command socket lives in memory: shared folders (a Mac's) cannot hold sockets.
    service = {'image': IMAGE, 'user': f'{os.getuid()}:{os.getgid()}', 'command': ['serve'],
               'volumes': [str(state / 'config') + ':/etc/headscale:ro', str(state / 'lib') + ':/var/lib/headscale'],
               'tmpfs': [f'/var/run/headscale:mode=0700,uid={os.getuid()},gid={os.getgid()}'],
               'ports': ['80:80', '443:443', '3478:3478/udp'], 'restart': 'unless-stopped'}
    write(state / 'compose.json', json.dumps({'name': project, 'services': {'headscale': service}}, indent=2) + '\n')
    write(state / 'installation.json', json.dumps({'version': 1, 'domain': domain, 'project': project}, indent=2) + '\n')
    return state


def installation(directory):
    state = Path(directory)
    info = state.lstat()
    if not state.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The installation directory must be a private real directory you own')
    return state, json.loads((state / 'installation.json').read_text())


def headscale(state, *arguments):
    """Run Headscale's own command line inside its container; output stays here."""
    result = subprocess.run(['docker', 'compose', '-f', str(state / 'compose.json'), 'exec', '-T', 'headscale',
                             'headscale', *arguments, '--output', 'json'],
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise SystemExit('Headscale refused: ' + (result.stderr.strip().splitlines() or ['no detail'])[-1][:200])
    return json.loads(result.stdout or 'null')


def user_id(state, name, create):
    for row in headscale(state, 'users', 'list') or []:
        if row.get('name') == name:
            return row['id']
    if not create:
        raise SystemExit('No such member: ' + name)
    return headscale(state, 'users', 'create', name)['id']


def key_for(state, name, target):
    """A one-time key, valid for one hour, written to a new owner-only file (never printed)."""
    target = Path(target)
    if not target.is_absolute() or target.exists() or target.is_symlink():
        raise SystemExit('Give a new absolute path for the key file')
    value = headscale(state, 'preauthkeys', 'create', '--user', str(user_id(state, name, True)), '--expiration', '1h')
    key = value.get('key') if isinstance(value, dict) else None
    if not isinstance(key, str) or not key:
        raise SystemExit('Headscale did not return a key')
    write(target, key + '\n')


def approve(state, registration, name):
    """Let a phone or computer that signed in from the Tailscale app join as this member."""
    if not REGISTRATION.fullmatch(registration):
        raise SystemExit('Copy the registration key the sign-in page shows')
    headscale(state, 'nodes', 'register', '--user', name, '--key', registration)


def status(state):
    nodes = headscale(state, 'nodes', 'list') or []
    return {'members': len(headscale(state, 'users', 'list') or []), 'devices': len(nodes),
            'online': sum(1 for row in nodes if row.get('online'))}


def main():
    parser = argparse.ArgumentParser(description='Coordination server for a private network of GuDuu home servers')
    parser.add_argument('--directory', required=True)
    parser.add_argument('--domain', help='Generate a new installation for this domain')
    parser.add_argument('--start', action='store_true')
    parser.add_argument('--key-for', metavar='MEMBER', help='Write a one-time key (1 hour) that lets a server join as this member')
    parser.add_argument('--key-file', help='New absolute path for that key; it is never printed')
    parser.add_argument('--approve', metavar='REGISTRATION', help='Approve a device that signed in from the Tailscale app')
    parser.add_argument('--user', metavar='MEMBER', help='The member a device is approved for')
    parser.add_argument('--status', action='store_true')
    args = parser.parse_args()
    if args.domain:
        try:
            state = generate(args.directory, args.domain)
        except ValueError as error:
            raise SystemExit(str(error))
        print('Configuration generated. Point ' + domain_name(args.domain) + ' at this server, open TCP 80 and 443 and UDP 3478.')
    state, saved = installation(args.directory)
    if args.start:
        if shutil.which('docker') is None:
            raise SystemExit('Install Docker and docker compose first')
        subprocess.run(['docker', 'compose', '-f', str(state / 'compose.json'), 'up', '-d'], check=True)
        print('Coordination server: https://' + saved['domain'])
    try:
        if args.key_for or args.key_file:
            if not (args.key_for and args.key_file):
                raise SystemExit('Give --key-for with --key-file')
            key_for(state, user_name(args.key_for), args.key_file)
            print('One-time key written to ' + args.key_file + ' (valid for 1 hour). On the home server: setup.py '
                  '--mesh-server https://' + saved['domain'] + ' --mesh-key-file <that file> ...')
        if args.approve or args.user:
            if not (args.approve and args.user):
                raise SystemExit('Give --approve with --user')
            approve(state, args.approve, user_name(args.user))
            print('Device approved.')
    except ValueError as error:
        raise SystemExit(str(error))
    if args.status:
        print(json.dumps(status(state)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
