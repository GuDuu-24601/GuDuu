# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A private network for a home server that the internet cannot reach (phase 4 fallback).

When neither
IPv6 nor port forwarding lets other devices in, the owner's devices and invited friends
join a WireGuard network with NAT traversal (Tailscale clients and a coordination
server such as Headscale, see distro/mesh-coordinator). The coordination server only
introduces devices; it relays encrypted traffic only when no direct path is found.

The domain keeps being the Matrix server name. Its public A record points at the
server's address inside the network (100.64.0.0/10), so only network members reach it,
and the certificate comes from a DNS challenge because nothing outside can connect.
Servers outside the network cannot federate with it.
"""
import ipaddress
import json
import re
import subprocess
from urllib.parse import urlsplit

# Tailscale's client (BSD-3-Clause), pinned like the other service images.
IMAGE = 'tailscale/tailscale:v1.106.6@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45'
# Addresses Tailscale and Headscale hand out. Synapse refuses private ranges by default.
RANGES = ('100.64.0.0/10', 'fd7a:115c:a1e0::/48')
KEY = re.compile(r'[A-Za-z0-9._~+/=-]{16,512}')
HOST = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')


def server_url(value):
    """The coordination server, for example https://mesh.example.com (HTTPS, no path)."""
    value = value.strip() if isinstance(value, str) else ''
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        parts, port = None, None
    if (parts is None or parts.scheme != 'https' or not parts.hostname or not HOST.fullmatch(parts.hostname)
            or parts.username or parts.password or parts.path not in ('', '/') or parts.query or parts.fragment):
        raise ValueError('Use the coordination server\'s HTTPS address, for example https://mesh.example.com')
    return 'https://' + parts.hostname + ('' if port in (None, 443) else ':%d' % port)


def auth_key(raw):
    """A one-time key from the coordination server; it lets this server join once."""
    value = raw.decode('ascii', 'replace').strip() if isinstance(raw, bytes) else ''
    if not KEY.fullmatch(value):
        raise ValueError('The network key file must hold one key from the coordination server')
    return value


def address(value):
    """An address inside the network, or None."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    return str(ip) if any(ip in ipaddress.ip_network(r) for r in RANGES) else None


def service(state, server, hostname):
    """The client container. It uses the host's network so Synapse's connections to other
    servers in the network, and theirs to this one, take the WireGuard interface."""
    return {
        'image': IMAGE, 'network_mode': 'host', 'cap_add': ['NET_ADMIN', 'NET_RAW'],
        'devices': ['/dev/net/tun:/dev/net/tun'],
        'env_file': [str(state / 'secrets/mesh.env')],
        'environment': {
            'TS_STATE_DIR': '/var/lib/tailscale', 'TS_USERSPACE': 'false', 'TS_AUTH_ONCE': 'true',
            'TS_ACCEPT_DNS': 'false', 'TS_HOSTNAME': hostname,
            'TS_EXTRA_ARGS': '--login-server=' + server,
        },
        'volumes': [str(state / 'mesh') + ':/var/lib/tailscale'],
        'healthcheck': {'test': ['CMD', 'tailscale', 'ip', '-4'], 'interval': '15s', 'timeout': '5s', 'retries': 20},
    }


def hostname(domain):
    label = re.sub(r'[^a-z0-9-]', '-', domain.split('.', 1)[0])[:40].strip('-') or 'server'
    return 'guduu-' + label


def homeserver(text):
    """Let Synapse reach other servers inside the network; every other private range stays refused."""
    if re.search(r'^ip_range_whitelist:', text, re.M):
        raise ValueError('Homeserver already sets ip_range_whitelist')
    return text.rstrip('\n') + '\n# A private network for federation (mesh.py)\nip_range_whitelist: ' + json.dumps(list(RANGES)) + '\n'


def status(compose_file):
    """Whether the client has joined, and this server's network address. Never shows peers."""
    try:
        result = subprocess.run(['docker', 'compose', '-f', str(compose_file), 'exec', '-T', 'mesh',
                                 'tailscale', 'status', '--json', '--peers=false'],
                                capture_output=True, text=True, timeout=30, check=False)
        value = json.loads(result.stdout) if result.returncode == 0 else {}
        own = value.get('Self') or {}
        ips = [a for a in (address(ip) for ip in own.get('TailscaleIPs') or []) if a and '.' in a]
        return {'joined': value.get('BackendState') == 'Running', 'address': ips[0] if ips else None}
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        return {'joined': False, 'address': None}
