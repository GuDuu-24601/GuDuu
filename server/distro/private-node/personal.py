# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The personal AI service and IP-only HTTPS for a self-hosted private node.

A self-hosted node is installed with the personal service in
self-host mode; its operator picks the model provider on the node's setup page, never in
the App. A home server often has only an IP address, so `--address` installs without a
domain: the installer creates a private certificate authority for this node, a server
certificate for the IP, and makes every service on the node trust that authority. The
App pins the authority's SHA-256 fingerprint the first time it connects.
"""
import datetime
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import secrets

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PERSONAL_PORT = 8095
# Apple refuses TLS server certificates valid for more than 825 days.
LEAF_DAYS = 820
CA_YEARS = 10
BUNDLE = '/etc/ssl/certs/ca-certificates.crt'
SYSTEM_BUNDLES = ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt', '/etc/ssl/cert.pem')
SETUP_COMMAND = "python -c 'import app; app.setup_link()'"


def address(value):
    """A literal IPv4 address the node is reached at (normally its LAN address)."""
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError('Use a literal IPv4 address, for example 192.168.1.20') from None
    if parsed.version != 4 or parsed.is_unspecified or parsed.is_multicast or parsed.is_loopback:
        raise ValueError('Use the IPv4 address other devices reach this server at')
    return str(parsed)


def _pem_key(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def fingerprint(certificate):
    digest = hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    return ':'.join(digest[i:i + 2] for i in range(0, len(digest), 2))


def create_tls(state, host, write, now=None):
    """Write tls/ca.pem, tls/server.pem, tls/server.key and tls/ca-bundle.crt.

    The authority's key is used once and never written to disk: renewing the server
    certificate means a new authority, so a stolen backup cannot mint certificates."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    directory = Path(state) / 'tls'
    directory.mkdir(mode=0o700)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'GuDuu node ' + host + ' ' + secrets.token_hex(4))])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - datetime.timedelta(minutes=5))
          .not_valid_after(now + datetime.timedelta(days=365 * CA_YEARS))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
            .issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=LEAF_DAYS))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    ca_pem = ca.public_bytes(serialization.Encoding.PEM)
    write(directory / 'ca.pem', ca_pem)
    write(directory / 'server.pem', leaf.public_bytes(serialization.Encoding.PEM) + ca_pem)
    write(directory / 'server.key', _pem_key(key))
    system = next((Path(p) for p in SYSTEM_BUNDLES if Path(p).is_file()), None)
    if system is None:
        import certifi
        system = Path(certifi.where())
    write(directory / 'ca-bundle.crt', system.read_bytes().rstrip(b'\n') + b'\n' + ca_pem)
    # Caddy reads the key as its own user inside the container; the directory stays private.
    for file in directory.iterdir():
        os.chmod(file, 0o644 if file.suffix in ('.pem', '.crt') else 0o600)
    return fingerprint(ca)


def trust(service, state):
    """Make a service trust this node's authority as well as the public ones."""
    service.setdefault('volumes', []).append(str(Path(state) / 'tls/ca-bundle.crt') + ':' + BUNDLE + ':ro')
    service.setdefault('environment', {}).update(SSL_CERT_FILE=BUNDLE, REQUESTS_CA_BUNDLE=BUNDLE)
    return service


def services(state, project, root, origin, server_name, uid, write):
    """Compose services for the personal API in self-host mode, with a private data key."""
    data = Path(state) / 'personal'
    data.mkdir(mode=0o700)
    write(data / 'key', secrets.token_bytes(32))
    environment = {'PERSONAL_NODE_MODE': 'selfhost', 'PERSONAL_AI_DATA': '/data',
                   'PERSONAL_AI_ORIGIN': origin, 'PERSONAL_AI_SERVER': server_name,
                   'PERSONAL_AI_MATRIX': 'http://synapse:8008'}
    base = {'image': project + '-personal:local', 'user': uid, 'environment': environment,
            'volumes': [str(data) + ':/data'], 'extra_hosts': ['host.docker.internal:host-gateway']}
    return {
        'personal-install': {**base, 'build': {'context': str(root), 'dockerfile': 'editions/global/personal/Dockerfile'},
                             'command': ['python', '-c', 'import app; app.install()']},
        'personal-api': {**base, 'depends_on': {'personal-install': {'condition': 'service_completed_successfully'},
                                                'synapse': {'condition': 'service_started'}},
                         'command': ['gunicorn', '--bind', '0.0.0.0:%d' % PERSONAL_PORT, '--workers', '2',
                                     '--threads', '8', '--timeout', '180', '--error-logfile', '-', 'app:app']},
    }


CADDY_ROUTE = '''    handle /personal-ai/* {
        reverse_proxy personal-api:%d
    }
''' % PERSONAL_PORT

# One address, laid out like GuDuu's own service so the Apps work unchanged: the
# authentication service under /auth/, Matrix under /_matrix/, personal AI under
# /personal-ai/, and identity pages at the root.
SITE = """    header Referrer-Policy strict-origin
    @denied expression `{http.request.header.Origin} != "" && {http.request.header.Origin} != "NODE"`
    respond @denied 403
    @private path /auth/api/admin /auth/api/admin/* /auth/metrics /_synapse/admin/*
    respond @private 404
    redir /auth /auth/ 308
    handle /auth/* {
        reverse_proxy mas:8080
    }
    handle /assets/guduu/* {
        rewrite * /auth{uri}
        reverse_proxy mas:8080
    }
    @compat path_regexp ^/_matrix/client/[^/]+/(login|logout|refresh)(/all)?$
    handle @compat {
        reverse_proxy mas:8080
    }
ROUTE
    @matrix path /.well-known/matrix/client /.well-known/matrix/server /_matrix/* /_synapse/client/*
    handle @matrix {
        reverse_proxy synapse:8008
    }
    handle {
        reverse_proxy identity:8090
    }
}
"""

# An IP address: this node's own authority, nothing on port 80.
IP_CADDY = """{
    auto_https off
    default_sni HOST
}
https://HOST:443 {
    tls /tls/server.pem /tls/server.key
""" + SITE

# A domain: Caddy obtains and renews a public certificate (ACME). Without a DNS provider
# the challenge is answered on port 80 or 443; with one, by a DNS record, so a home line
# whose provider blocks both ports can still get a certificate.
DOMAIN_CADDY = """SITE_ADDRESS {
TLS_BLOCK
""" + SITE

# DNS providers whose Caddy module the installer can build, pinned to one version. The
# token is read from the environment, never written into the Caddyfile.
DNS_PROVIDERS = {'cloudflare': 'github.com/caddy-dns/cloudflare@v0.2.4'}
DNS_TOKEN = 'GUDUU_DNS_TOKEN'
CADDY_BUILDER = 'caddy:2.10-builder-alpine@sha256:4cff3ae272ea05842adb4546e35961e4947aeea65f80fa1eb62a35b960e84971'


def caddy(host, node, own_authority, port=443, dns=None, number_key=None):
    if own_authority:
        return IP_CADDY.replace('HOST', host).replace('NODE', node).replace('ROUTE\n', CADDY_ROUTE)
    tls = '' if dns is None else '    tls {\n        dns %s {env.%s}\n    }\n' % (dns, DNS_TOKEN)
    if number_key is not None:
        # The node's public number key: GuDuu's number service reads it to check the node holds this name.
        if not re.fullmatch('[0-9a-f]{64}', number_key):
            raise ValueError('Invalid number key')
        tls += ('    handle /.well-known/guduu/number-key {\n        header Content-Type application/json\n'
                '        respond `{"key":"%s"}` 200\n    }\n' % number_key)
    return (DOMAIN_CADDY.replace('SITE_ADDRESS', host if port == 443 else '%s:%d' % (host, port))
            .replace('TLS_BLOCK\n', tls).replace('NODE', node).replace('ROUTE\n', CADDY_ROUTE))


def caddy_build(runtime_image, dns):
    """A Dockerfile for Caddy with one pinned DNS module (Go checks the module sums)."""
    return ('FROM ' + CADDY_BUILDER + ' AS builder\n'
            'RUN xcaddy build --with ' + DNS_PROVIDERS[dns] + '\n'
            'FROM ' + runtime_image + '\n'
            'COPY --from=builder /usr/bin/caddy /usr/bin/caddy\n')


def dns_token(raw):
    """The provider API token from an owner-only file: one line of printable ASCII."""
    value = raw.decode('ascii', 'replace').strip() if isinstance(raw, bytes) else ''
    # Characters a Compose env file reads literally (no quotes, spaces or comments).
    if not re.fullmatch(r'[A-Za-z0-9._~+/=-]{16,512}', value):
        raise ValueError('The DNS token file must hold one API token on a single line')
    return value
