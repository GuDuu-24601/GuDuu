#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only private-node diagnostics. Never prints command output or credentials."""
import argparse
import importlib.util
import ipaddress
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

_spec = importlib.util.spec_from_file_location('private_node_mesh', Path(__file__).with_name('mesh.py'))
mesh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mesh)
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


def origin(domain, port=443):
    return 'https://' + domain + ('' if port == 443 else ':%d' % port)


def federation_endpoints(domain, port=443):
    """What another Matrix server fetches first: delegation, version and signing keys.

    Off 443 no delegation can be served; other servers try port 8448 or an SRV record."""
    node = origin(domain, port)
    delegation = (('federation_well_known', node + '/.well-known/matrix/server',
                   lambda v: v.get('m.server') == domain + ':443'),) if port == 443 else ()
    return delegation + (
        ('federation_version', node + '/_matrix/federation/v1/version', lambda v: isinstance(v.get('server'), dict)),
        ('federation_keys', node + '/_matrix/key/v2/server',
         lambda v: v.get('server_name') == domain and bool(v.get('verify_keys'))),
    )


def srv_route(domain, port):
    """Whether _matrix-fed._tcp points other servers at this port (needs dig); None if unknown."""
    if shutil.which('dig') is None:
        return None
    answer = command(['dig', '+short', '+time=3', '+tries=1', 'SRV', '_matrix-fed._tcp.' + domain])
    if answer is None:
        return None
    rows = [line.split() for line in answer.splitlines()]
    return any(len(r) == 4 and r[2] == str(port) and r[3].rstrip('.').lower() == domain for r in rows)


# Routable documentation addresses: connecting a UDP socket only consults the routing
# table, so no packet leaves this machine.
PROBE = {socket.AF_INET: '192.0.2.1', socket.AF_INET6: '2001:db8::1'}


def source_address(family):
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((PROBE[family], 9))
            return probe.getsockname()[0].split('%')[0]
    except OSError:
        return None


def stable_ipv6():
    """This machine's public IPv6 addresses, without temporary (privacy) ones."""
    if platform.system() == 'Darwin':
        output = command(['ifconfig']) or ''
    else:
        output = command(['ip', '-o', '-6', 'addr', 'show', 'scope', 'global']) or ''
    found = []
    for line in output.splitlines():
        match = re.search(r'inet6 ([0-9a-fA-F:]+)', line)
        if not match or 'temporary' in line or 'deprecated' in line:
            continue
        try:
            value = ipaddress.ip_address(match[1])
        except ValueError:
            continue
        if value.is_global and str(value) not in found:
            found.append(str(value))
    return found


def gateway():
    """The default IPv4 router, from the routing table."""
    if platform.system() == 'Darwin':
        match = re.search(r'gateway: (\d+\.\d+\.\d+\.\d+)', command(['route', '-n', 'get', 'default']) or '')
        return match[1] if match else None
    try:
        for line in Path('/proc/net/route').read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 2 and fields[1] == '00000000':
                return str(ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1]))
    except (OSError, ValueError):
        return None
    return None


def router_address(router):
    """The router's public IPv4 address over NAT-PMP (RFC 6886); None if it does not answer."""
    if router is None:
        return None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as query:
            query.settimeout(2)
            query.sendto(b'\x00\x00', (router, 5351))
            reply, sender = query.recvfrom(16)
    except OSError:
        return None
    if sender[0] != router or len(reply) < 12 or reply[:4] != b'\x00\x80\x00\x00':
        return None
    return str(ipaddress.IPv4Address(reply[8:12]))


def resolved(domain, family):
    try:
        return sorted({row[4][0] for row in socket.getaddrinfo(domain, None, family, socket.SOCK_STREAM)})
    except OSError:
        return []


def wsl():
    return platform.system() == 'Linux' and 'microsoft' in platform.release().lower()


def local_address(value):
    """Whether this computer holds the address (it can bind to it)."""
    try:
        family = socket.AF_INET6 if ':' in value else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.bind((value, 0))
        return True
    except OSError:
        return False


def reach(domain, port=443, network=None):
    """How the internet could reach this machine: IPv6 first, then IPv4 port forwarding.

    Read-only: DNS lookups and one NAT-PMP question to the local router. Whether the
    router or provider lets connections in can only be confirmed from outside. In a
    private network only its members reach the server, so the internet is not checked."""
    findings = []

    def add(code, status, detail, remedy=''):
        findings.append({'check': code, 'status': status, 'detail': detail, 'remedy': remedy})

    if network:
        add('mesh', 'manual', 'This server is in a private network; the internet does not reach it, and does not need to.',
            'On a phone, join the network in the Tailscale app' + (' (coordination server ' + network['server'] + ')'
            if 'server' in network else '') + ', then open ' + origin(domain, port) + ' with Wi-Fi turned off; '
            'it must show the GuDuu sign-in page.')
        if platform.system() == 'Darwin':
            add('sleep', 'action', 'This is a Mac.',
                'Other devices cannot reach it while it sleeps: keep it awake on power (System Settings > Battery or Energy).')
        return findings

    ports = 'TCP ' + str(port) + ('' if port != 443 else ' (and 80 for the certificate)')
    mine6, named6 = stable_ipv6(), resolved(domain, socket.AF_INET6)
    if not mine6:
        add('ipv6', 'unavailable', 'This computer has no public IPv6 address.',
            'Turn on IPv6 on the router if your provider offers it; otherwise use IPv4 port forwarding.')
    elif set(mine6) & set(named6):
        add('ipv6', 'pass', 'The AAAA record points at this computer.',
            'Let ' + ports + ' in to this computer in the router\'s IPv6 firewall.')
    else:
        add('ipv6', 'fail', 'This computer has a public IPv6 address the domain does not point at.',
            'Add an AAAA record for ' + domain + ': ' + mine6[0] + ' (and keep it updated if it changes).')
    local, named4 = source_address(socket.AF_INET), resolved(domain, socket.AF_INET)
    try:
        public_local = local is not None and ipaddress.ip_address(local).is_global
    except ValueError:
        public_local = False
    if local is None:
        add('ipv4', 'unavailable', 'This computer has no IPv4 route.')
    elif public_local:
        add('ipv4', 'pass' if local in named4 else 'fail', 'This computer has a public IPv4 address.',
            'Let ' + ports + ' in.' if local in named4 else 'Point the A record for ' + domain + ' at ' + local + '.')
    else:
        external = router_address(gateway())
        if external is None:
            add('ipv4', 'unknown', 'This computer is behind a router that did not report its public address.',
                'On the router, forward ' + ports + ' to ' + local + ' and point the A record at the router\'s public '
                'address. If that address is between 100.64.0.0 and 100.127.255.255, or the provider shares it, '
                'forwarding cannot work: use IPv6 or a small cloud server.')
        elif not ipaddress.ip_address(external).is_global:
            add('ipv4', 'fail', 'The provider shares one public IPv4 address among customers (carrier-grade NAT).',
                'Port forwarding cannot work on this line. Use IPv6, or a small cloud server.')
        elif external in named4:
            add('ipv4', 'action', 'The A record points at the router.', 'On the router, forward ' + ports + ' to ' + local + '.')
        else:
            add('ipv4', 'fail', 'The A record does not point at the router\'s public address.',
                'Point the A record for ' + domain + ' at ' + external + ' (dynamic DNS keeps it updated), '
                'then forward ' + ports + ' to ' + local + ' on the router.')
    if wsl():
        add('wsl', 'action', 'This is WSL2 on Windows.',
            'Docker Desktop publishes the ports on Windows; with Docker inside WSL2 instead, turn on mirrored '
            'networking. Allow ' + ports + ' in Windows Defender Firewall.')
    if platform.system() == 'Darwin':
        add('sleep', 'action', 'This is a Mac.',
            'Other servers and your phone cannot reach it while it sleeps: keep it awake on power '
            '(System Settings > Battery or Energy) and allow incoming connections for Docker in the firewall.')
    add('outside', 'manual', 'Reachable from this computer does not prove reachable from the internet.',
        'Open ' + origin(domain, port) + ' on a phone with Wi-Fi turned off; it must show the GuDuu sign-in page.')
    return findings


def federation_mode(state):
    try:
        if private(state / 'federation.json'):
            mode = json.loads((state / 'federation.json').read_text()).get('mode')
            return mode if mode in ('off', 'allowlist', 'open') else None
    except (OSError, ValueError, AttributeError):
        return None
    return 'off'


def numbers_ready(path):
    """The refill service's last report: free numbers left and no error."""
    try:
        status = json.loads(Path(path).read_text())
        return status.get('error') is None and status['held'] > status['used']
    except (OSError, ValueError, KeyError, TypeError):
        return False


def numbers_error(path):
    """The error the refill service last reported, or None."""
    try:
        value = json.loads(Path(path).read_text()).get('error')
        return value if isinstance(value, str) else None
    except (OSError, ValueError, AttributeError):
        return None


NUMBER_REMEDIES = {
    'KEY_CHANGED': 'GuDuu already knows this server name with a different key, so it gives this installation no '
                   'numbers. This happens when the server is installed again into a new directory. Restore the earlier '
                   'installation directory (its secrets/ hold the key) and start that one; a lost key cannot be moved '
                   'to a new installation yet, so otherwise use a new domain.',
    'SERVICE_UNREACHABLE': 'This server cannot reach GuDuu\'s number service. Check its outgoing HTTPS access.',
}


def orders_waiting(path):
    """How many of GuDuu's number adjustment orders wait for this server's administrator."""
    try:
        value = json.loads(Path(path).read_text()).get('orders_waiting', 0)
        return value if type(value) is int else 0
    except (OSError, ValueError, AttributeError):
        return 0


def diagnose(directory, domain, online=False, runtime=False, port=443, reachability=False):
    if not DOMAIN.fullmatch(domain) or len(domain) > 180:
        raise ValueError('Invalid domain name')
    state = Path(directory)
    if not state.is_absolute():
        raise ValueError('The installation directory must be an absolute path')
    checks = []
    network = None

    def add(code, ok, remedy):
        checks.append({'check': code, 'status': 'pass' if ok else 'fail', 'remedy': '' if ok else remedy})

    add('host', platform.system() in ('Linux', 'Darwin'), 'Use Linux, a Mac with Docker Desktop, or WSL2 on Windows.')
    engine = command(['docker', 'info', '--format', '{{json .}}'])
    try:
        info = json.loads(engine or '{}')
        linux = info.get('OSType') == 'linux'
        memory = int(info.get('MemTotal', 0)) >= 4 * 1024**3
    except (ValueError, TypeError, AttributeError):
        linux = memory = False
    add('docker', linux, 'Install and start Docker, switch to Linux containers, then try again.')
    add('build_memory', memory, 'Give Docker at least 4 GiB of memory to build the sign-in and identity services.')
    add('compose', command(['docker', 'compose', 'version', '--short']) is not None,
        'Install Docker Compose v2. On a Mac with Homebrew, also add "cliPluginsExtraDirs": '
        '["/opt/homebrew/lib/docker/cli-plugins"] to ~/.docker/config.json.')
    if platform.system() == 'Darwin':
        # Colima shares only the home folder with its Linux machine by default.
        home = Path.home().resolve()
        add('mac_shared_folder', state.resolve() == home or home in state.resolve().parents,
            'On a Mac keep the installation inside your home folder; Docker shares it with its Linux machine.')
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
                    matches = saved.get('version') == 2 and saved.get('domain') == domain and saved.get('port', 443) == port
                    network = saved.get('network') if isinstance(saved.get('network'), dict) else None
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
                expected = {'postgres', 'identity-schema', 'identity', 'mas', 'synapse', 'personal-install', 'personal-api', 'caddy',
                            *(['mesh'] if network and 'server' in network else []),
                            *(['numbers'] if (state / 'numbers.json').is_file() else [])}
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
        if (state / 'numbers.json').is_file():
            add('numbers', numbers_ready(state / 'numbers-status.json'),
                NUMBER_REMEDIES.get(numbers_error(state / 'numbers-status.json'),
                'The server has no free GuDuu numbers yet. For a server in a private network add the TXT record the '
                'installer printed; otherwise check that GuDuu\'s number service is reachable (numbers-status.json '
                'in the installation directory shows the last answer).'))
            add('number_orders', not orders_waiting(state / 'numbers-status.json'),
                'GuDuu sent a number adjustment order for this server. Review it with: docker compose -f %s exec -T numbers '
                'python -m guduu_node_identity.number_inbox list, then accept or refuse it. Nothing changes until you answer.'
                % (state.resolve() / 'compose.json'))
        if network and 'server' in network:
            joined = mesh.status(state / 'compose.json')
            add('mesh_joined', joined['joined'] and bool(joined['address']),
                'The server has not joined the private network: check the coordination server address and that the key was unused and not expired (docker compose logs mesh).')
    if online:
        try:
            found = bool(socket.getaddrinfo(domain, port, type=socket.SOCK_STREAM))
        except OSError:
            found = False
        add('dns', found, 'Check the domain\'s A/AAAA records; a home network needs inbound access from the internet (run with --reach).')
        if network:
            named = [a for a in (mesh.address(x) for x in resolved(domain, socket.AF_INET)) if a]
            if 'server' in network:
                own = mesh.status(state / 'compose.json')['address'] if runtime else None
                ok = bool(named) and (own is None or own in named)
            else:
                ok = any(local_address(a) for a in named)
            add('mesh_dns', ok, 'Point the A record for ' + domain + ' at this server\'s address in the private network (100.x.y.z).')
        node = origin(domain, port)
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
        federating = federation_mode(state) not in (None, 'off')
        if federating:
            endpoints += federation_endpoints(domain, port)
            if port not in (443, 8448):
                route = srv_route(domain, port)
                if route is not None:
                    add('federation_srv', route, 'Add a DNS SRV record _matrix-fed._tcp.' + domain + ' with port ' + str(port) + ' and target ' + domain + '.')
        for name, url, validate in endpoints:
            try:
                ok = validate(public_json(url))
            except (OSError, ValueError):
                ok = False
            add('https_' + name, ok, 'Check the certificate, inbound ' + ('80/443' if port == 443 else str(port)) + ', gateway routes and services; redirects and skipped TLS checks are not accepted.')
    result = {'version': 1, 'ready': all(c['status'] == 'pass' for c in checks),
            'scope': {'online': online, 'runtime': runtime, 'reach': reachability}, 'checks': checks,
            'limitations': ['Mail delivery, real sign-in and cross-node permissions are not checked.', 'Reachable from this machine does not mean reachable from the internet; check again from another network.',
                            'While this computer is off or asleep, the App cannot reach it and Main AI\'s daily review does not run; other servers keep messages and retry.',
                            *(['In a private network only its members reach this server; servers outside it cannot federate with it.'] if network else [])]}
    if reachability:
        # Advice only: it never changes whether the node is ready.
        result['reach'] = reach(domain, port, network)
    return result


def installed_address(directory, domain, port):
    """Domain and port from the installation record when they were not given."""
    if domain is None or port is None:
        try:
            saved = json.loads((Path(directory).expanduser() / 'installation.json').read_text())
            if isinstance(saved, dict) and saved.get('version') == 2:
                domain = saved.get('domain') if domain is None else domain
                port = saved.get('port', 443) if port is None else port
        except (OSError, ValueError):
            pass
    return domain, 443 if port is None else port


def main():
    parser = argparse.ArgumentParser(description='Read-only checks for a GuDuu private node (starts no service, sends no mail)')
    parser.add_argument('--directory', required=True)
    parser.add_argument('--domain', help='The domain given to setup.py; read from the installation when it exists')
    parser.add_argument('--online', action='store_true', help='Also check DNS and the public HTTPS endpoints')
    parser.add_argument('--runtime', action='store_true', help='Check this installation\'s containers (read-only)')
    parser.add_argument('--port', type=int, help='The HTTPS port given to setup.py --port (default: the installation\'s, else 443)')
    parser.add_argument('--reach', action='store_true', help='Also check how the internet could reach this computer (IPv6, port forwarding)')
    args = parser.parse_args()
    args.domain, args.port = installed_address(args.directory, args.domain, args.port)
    if not args.domain:
        parser.error('give --domain: there is no installation in that directory yet')
    try:
        result = diagnose(args.directory, args.domain, args.online, args.runtime, args.port, args.reach)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ready'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
