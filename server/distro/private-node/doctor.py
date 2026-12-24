#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only private-node diagnostics. Never prints command output or credentials."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import stat
import subprocess
import urllib.request

DOMAIN = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')


def command(arguments):
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=20, check=False)
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def public_json(url):
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(urllib.request.Request(url, headers={'Accept': 'application/json'}), timeout=10) as response:
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536:
            raise ValueError('Invalid response')
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError('Invalid document')
        return value


def private(path, directory=False):
    try:
        info = path.lstat()
        return (info.st_uid == os.getuid() and not info.st_mode & 0o077
                and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)))
    except OSError:
        return False


def federation_endpoints(domain):
    """What another Matrix server fetches first: delegation, version and signing keys."""
    node = 'https://' + domain
    return (
        ('federation_well_known', node + '/.well-known/matrix/server', lambda v: v.get('m.server') == domain + ':443'),
        ('federation_version', node + '/_matrix/federation/v1/version', lambda v: isinstance(v.get('server'), dict)),
        ('federation_keys', node + '/_matrix/key/v2/server',
         lambda v: v.get('server_name') == domain and bool(v.get('verify_keys'))),
    )


def federation_mode(state):
    try:
        if private(state / 'federation.json'):
            mode = json.loads((state / 'federation.json').read_text()).get('mode')
            return mode if mode in ('off', 'allowlist', 'open') else None
    except (OSError, ValueError, AttributeError):
        return None
    return 'off'


def diagnose(directory, domain, online=False, runtime=False):
    if not DOMAIN.fullmatch(domain) or len(domain) > 180:
        raise ValueError('Invalid domain name')
    state = Path(directory)
    if not state.is_absolute():
        raise ValueError('The installation directory must be an absolute path')
    checks = []

    def add(code, ok, remedy):
        checks.append({'check': code, 'status': 'pass' if ok else 'fail', 'remedy': '' if ok else remedy})

    add('host', platform.system() in ('Linux', 'Darwin'), 'Use Linux, or a Mac with Docker Desktop.')
    engine = command(['docker', 'info', '--format', '{{json .}}'])
    try:
        info = json.loads(engine or '{}')
        linux = info.get('OSType') == 'linux'
        memory = int(info.get('MemTotal', 0)) >= 4 * 1024**3
    except (ValueError, TypeError, AttributeError):
        linux = memory = False
    add('docker', linux, 'Install and start Docker, switch to Linux containers, then try again.')
    add('build_memory', memory, 'Give Docker at least 4 GiB of memory to build the sign-in and identity services.')
    add('compose', command(['docker', 'compose', 'version', '--short']) is not None, 'Install Docker Compose v2.')
    parent = state if state.exists() else state.parent
    try:
        disk_ok = shutil.disk_usage(parent).free >= 15 * 1024**3
    except OSError:
        disk_ok = False
    add('disk', disk_ok, 'Keep at least 15 GiB free on the installation disk; Docker\'s virtual disk needs room too.')
    if state.exists() or state.is_symlink():
        valid = private(state, True)
        add('directory', valid, 'The installation directory must be a real directory you own, with mode 0700.')
        if valid:
            for name in ('installation.json', 'compose.json', 'identity.json', 'postgres.env', 'secrets'):
                add('private_' + name, private(state / name, name == 'secrets'), 'Check the installation files\' owner, private permissions and symbolic links.')
            if private(state / 'secrets', True):
                add('smtp', private(state / 'secrets/smtp.json'), 'Import a mail configuration you own with mode 0600; the check sends no mail.')
            if private(state / 'installation.json'):
                try:
                    saved = json.loads((state / 'installation.json').read_text())
                    matches = saved.get('version') == 2 and saved.get('domain') == domain
                except (OSError, ValueError, AttributeError):
                    matches = False
                add('installation', matches, 'The directory does not match the domain, or its installation record is damaged; do not overwrite it.')
    else:
        add('parent', state.parent.is_dir(), 'Create the installation directory\'s parent first, then generate the configuration.')
    if runtime:
        runtime_ok = False
        # Only use the owner's generated private Compose file; never show its output.
        if private(state, True) and private(state / 'compose.json'):
            raw = command(['docker', 'compose', '-f', str(state / 'compose.json'),
                           'ps', '--all', '--format', 'json'])
            try:
                rows = json.loads(raw) if raw and raw.lstrip().startswith('[') else [json.loads(line) for line in (raw or '').splitlines() if line.strip()]
                expected = {'postgres', 'identity-schema', 'identity', 'mas', 'synapse', 'personal-install', 'personal-api', 'caddy'}
                by_service = {row['Service']: row for row in rows}
                runtime_ok = expected.issubset(by_service)
                for name in expected:
                    row = by_service.get(name, {})
                    if name in ('identity-schema', 'personal-install'):
                        runtime_ok = runtime_ok and row.get('State') == 'exited' and row.get('ExitCode') == 0
                    else:
                        runtime_ok = runtime_ok and row.get('State') == 'running' and row.get('Health', '') in ('', 'healthy')
            except (ValueError, TypeError, KeyError, AttributeError):
                runtime_ok = False
        add('containers', bool(runtime_ok), 'Check this installation\'s containers: setup and build steps must exit successfully, every other service must run and be healthy. Do not delete data volumes to retry.')
    if online:
        try:
            resolved = bool(socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM))
        except OSError:
            resolved = False
        add('dns', resolved, 'Check the domain\'s A/AAAA records; a home network needs inbound access from the internet or a tunnel.')
        node = 'https://' + domain
        # One address, laid out like GuDuu's own service.
        endpoints = (
            ('discovery', node + '/.well-known/guduu-node',
             lambda v: v.get('version') == 1 and all(v.get(k) == node for k in
                ('origin', 'homeserver', 'authorization_origin', 'identity_origin'))),
            ('identity', node + '/.well-known/openid-configuration', lambda v: v.get('issuer') == node),
            ('authentication', node + '/_matrix/client/v1/auth_metadata', lambda v: v.get('issuer') == node + '/auth/'),
            ('matrix', node + '/_matrix/client/versions',
             lambda v: isinstance(v.get('versions'), list) and bool(v['versions'])),
        )
        if federation_mode(state) not in (None, 'off'):
            endpoints += federation_endpoints(domain)
        for name, url, validate in endpoints:
            try:
                ok = validate(public_json(url))
            except (OSError, ValueError):
                ok = False
            add('https_' + name, ok, 'Check the certificate, inbound 80/443, gateway routes and services; redirects and skipped TLS checks are not accepted.')
    return {'version': 1, 'ready': all(c['status'] == 'pass' for c in checks),
            'scope': {'online': online, 'runtime': runtime}, 'checks': checks,
            'limitations': ['Mail delivery, real sign-in and cross-node permissions are not checked.', 'Reachable from this machine does not mean reachable from the internet; check again from another network.']}


def main():
    parser = argparse.ArgumentParser(description='Read-only checks for a GuDuu private node (starts no service, sends no mail)')
    parser.add_argument('--directory', required=True)
    parser.add_argument('--domain', required=True)
    parser.add_argument('--online', action='store_true', help='Also check DNS and the public HTTPS endpoints')
    parser.add_argument('--runtime', action='store_true', help='Check this installation\'s containers (read-only)')
    args = parser.parse_args()
    try:
        result = diagnose(args.directory, args.domain, args.online, args.runtime)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ready'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
