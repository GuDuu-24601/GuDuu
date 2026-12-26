#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Matrix federation for a self-hosted GuDuu node: off, allowlist or open.

Federation is off by
default; the server's owner turns it on. Only a node installed on a domain can federate,
because its domain is its permanent Matrix server name. Only invite-only external
conversations federate (see guduu_federation_guard.py).

    python3 distro/private-node/federation.py --directory DIR --status
    python3 distro/private-node/federation.py --directory DIR --mode open
    python3 distro/private-node/federation.py --directory DIR --mode allowlist --server partner.example
    python3 distro/private-node/federation.py --directory DIR --mode open --block spam.example

The setup page offers the same switch: it leaves a request for an offline helper
(`--agent`), which validates and applies it like this command.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import time

HERE = Path(__file__).resolve().parent
MODES = ('off', 'allowlist', 'open')
BEGIN, END = '# BEGIN GuDuu federation (managed by federation.py)', '# END GuDuu federation'
MODULE = 'guduu_federation_guard'
REQUESTS = 'federation-requests'
# Copied next to the guard so the offline helper and Synapse's launcher can run them.
HELPERS = ('federation.py', 'synapse_runner.py')
SERVER = re.compile(r'(?=.{1,255}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?::[0-9]{1,5})?')
LISTENER_OFF, LISTENER_ON = '      - names: [client]\n', '      - names: [client, federation]\n'


def servers(values, own=None):
    result = []
    for value in values:
        value = value.strip().lower().rstrip('.') if isinstance(value, str) else ''
        if not SERVER.fullmatch(value):
            raise ValueError('Use Matrix server names such as partner.example')
        if value == own:
            raise ValueError('This server cannot be listed as another server')
        if value not in result:
            result.append(value)
    if len(result) > 1000:
        raise ValueError('At most 1000 servers')
    return result


def settings(mode, allowed=(), blocked=(), own=None):
    if mode not in MODES:
        raise ValueError('Federation is off, allowlist or open')
    allowed, blocked = servers(allowed, own), servers(blocked, own)
    if mode == 'allowlist' and not allowed:
        raise ValueError('An allowlist needs at least one server')
    if mode != 'allowlist' and allowed:
        raise ValueError('Servers to federate with are only used with an allowlist')
    return {'version': 1, 'mode': mode, 'servers': allowed, 'blocked': blocked}


def homeserver(text, config, delegate=False):
    """Synapse settings for the chosen mode, replacing any earlier managed block.

    A domain install always publishes its delegation (federation on 443), even while
    federation is off: other servers cache a missing delegation for up to an hour and
    would then try port 8448 after it is turned on. The federation API itself is only
    served while federation is on."""
    if BEGIN in text:
        text = text[:text.index(BEGIN)].rstrip('\n') + '\n'
    if text.count(LISTENER_OFF) + text.count(LISTENER_ON) != 1:
        raise ValueError('Unexpected homeserver listener')
    for key in ('modules:', 'federation_domain_whitelist:', 'serve_server_wellknown:', 'allow_public_rooms_over_federation:'):
        if re.search('^' + key, text, re.M):
            raise ValueError('Homeserver already sets ' + key)
    on = config['mode'] != 'off'
    text = text.replace(LISTENER_ON if not on else LISTENER_OFF, LISTENER_ON if on else LISTENER_OFF)
    lines = [BEGIN, 'serve_server_wellknown: ' + ('true' if on or delegate else 'false'),
             'allow_public_rooms_over_federation: false']
    if config['mode'] != 'open':
        # Off: no server at all; allowlist: only the named ones.
        lines.append('federation_domain_whitelist: ' + json.dumps(config['servers']))
    lines.append('modules:')
    lines.append('  - module: ' + MODULE + '.FederationGuard')
    lines.append('    config: ' + json.dumps({'mode': config['mode'], 'blocked': config['blocked']}))
    lines.append(END)
    return text + '\n'.join(lines) + '\n'


def install(state, config, write, domain=None):
    """Write federation.json, the guard module and the managed homeserver settings.

    Synapse's launcher (synapse_runner.py) restarts it when homeserver.yaml changes."""
    state = Path(state)
    modules = state / 'modules'
    if not modules.exists():
        modules.mkdir(mode=0o700)
    for name in (MODULE + '.py', *HELPERS):
        if (HERE / name).resolve() != (modules / name).resolve():
            write(modules / name, (HERE / name).read_text())
    requests = state / REQUESTS
    if not requests.exists():
        requests.mkdir(mode=0o700)
    write(state / 'federation.json', json.dumps(config, indent=2) + '\n')
    write(state / 'homeserver.yaml', homeserver((state / 'homeserver.yaml').read_text(), config, bool(domain)))
    report(state, config, write, domain)


def report(state, config, write, domain, error=None):
    """The status the setup page shows: the applied setting, or why a request was refused."""
    value = {'version': 1, 'available': bool(domain), 'domain': domain, 'mode': config['mode'],
             'servers': config['servers'], 'blocked': config['blocked'], 'applied': int(time.time()),
             'private_network': private_network(state)}
    if error:
        value['error'] = error
    write(Path(state) / REQUESTS / 'status.json', json.dumps(value) + '\n')


def private_network(state):
    """Whether the installer put this server in a private network (mesh.py): then only
    servers in the same network can reach it."""
    try:
        saved = json.loads((Path(state) / 'installation.json').read_text())
    except (OSError, ValueError):
        return False
    return isinstance(saved, dict) and isinstance(saved.get('network'), dict) and bool(saved['network'])


def agent(directory, interval=2.0, once=False):
    """The offline helper: apply requests the setup page leaves in federation-requests/.

    It has no network; the page can only ask, and every request is validated here as for
    the command line. IP installs keep federation off."""
    state, saved = installation(directory)
    domain = saved.get('domain') if saved.get('version') == 2 else None
    current = json.loads((state / 'federation.json').read_text())
    report(state, current, _write, domain)
    request = state / REQUESTS / 'request.json'
    while True:
        if request.is_file() and not request.is_symlink():
            raw = request.read_bytes()[:65537]
            request.unlink()
            try:
                body = json.loads(raw) if len(raw) <= 65536 else None
                if type(body) is not dict:
                    raise ValueError('Invalid request')
                if body.get('mode') != 'off' and not domain:
                    raise ValueError('An IP-only server cannot federate')
                config = settings(body.get('mode'), body.get('servers') or [], body.get('blocked') or [], domain)
                install(state, config, _write, domain)
                current = config
            except (ValueError, TypeError, AttributeError) as error:
                report(state, current, _write, domain, str(error)[:200])
        if once:
            return
        time.sleep(interval)


def _write(path, value):
    data = value.encode() if isinstance(value, str) else value
    temporary = Path(str(path) + '.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(data)
    os.replace(temporary, path)


def installation(directory):
    state = Path(directory)
    info = state.lstat()
    if not state.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The installation directory must be a private real directory you own')
    saved = json.loads((state / 'installation.json').read_text())
    return state, saved


def self_check(domain, port=443):
    """Fetch this server's federation endpoints through its public domain."""
    spec = importlib.util.spec_from_file_location('private_node_doctor', HERE / 'doctor.py')
    doctor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doctor)
    checks = doctor.federation_endpoints(domain, port)
    result = {}
    for name, url, valid in checks:
        try:
            result[name] = bool(valid(doctor.public_json(url)))
        except (OSError, ValueError):
            result[name] = False
    return result


def main():
    parser = argparse.ArgumentParser(description='GuDuu self-hosted node: chat with other servers (Matrix federation)')
    parser.add_argument('--directory', required=True)
    parser.add_argument('--status', action='store_true', help='Show the setting and check that other servers can reach this one')
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--server', action='append', default=[], help='A server to federate with in allowlist mode (repeatable)')
    parser.add_argument('--block', action='append', default=[], help='A server to block (repeatable)')
    parser.add_argument('--clear-blocked', action='store_true', help='Remove all blocks')
    parser.add_argument('--agent', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.agent:
        return agent(args.directory)
    state, saved = installation(args.directory)
    domain = saved.get('domain') if saved.get('version') == 2 else None
    current = json.loads((state / 'federation.json').read_text()) if (state / 'federation.json').is_file() else settings('off')
    if args.mode is None:
        print(json.dumps({'mode': current['mode'], 'servers': current['servers'], 'blocked': current['blocked'],
                          'private_network': bool(saved.get('network'))}, ensure_ascii=False))
        if saved.get('network') and current['mode'] == 'open':
            print('This server is in a private network: only servers in the same network can reach it, so prefer --mode allowlist.')
        if args.status and current['mode'] != 'off' and domain:
            checks = self_check(domain, saved.get('port', 443))
            print(json.dumps({'self_check': checks}, ensure_ascii=False))
            if not all(checks.values()):
                raise SystemExit('Other servers cannot reach this one yet: check DNS, port ' + str(saved.get('port', 443)) + ' and the certificate.')
        return
    if args.mode != 'off' and not domain:
        raise SystemExit('A server installed with only an IP address cannot federate; its server name must be a domain.')
    try:
        blocked = [] if args.clear_blocked else (args.block or current['blocked'])
        config = settings(args.mode, args.server, blocked, domain)
    except ValueError as error:
        raise SystemExit(str(error))
    install(state, config, _write, domain)
    print('Federation: ' + config['mode'])
    if config['mode'] != 'off':
        print('Only external conversations cross servers; existing chats, workspaces, avatar chats and task channels do not.')
        print('Messages in an external conversation are kept on every server taking part and cannot be withdrawn.')
    print('Chat restarts by itself within a few seconds. Then run --status to check that other servers can reach this one.')


if __name__ == '__main__':
    main()
