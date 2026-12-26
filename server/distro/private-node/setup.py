#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare an isolated private node using the repository's pinned service images.

Generating a bundle never starts services or changes DNS/firewalls. --start is explicit.
Requires Python dependencies from the repository lock and an existing Docker engine.
"""
import argparse
import importlib.util
import hashlib
import stat
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('private_node_bootstrap', ROOT / 'distro/staging/bootstrap.py')
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)
spec = importlib.util.spec_from_file_location('private_node_personal', Path(__file__).with_name('personal.py'))
personal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(personal)
spec = importlib.util.spec_from_file_location('private_node_federation', Path(__file__).with_name('federation.py'))
federation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(federation)
spec = importlib.util.spec_from_file_location('private_node_mesh', Path(__file__).with_name('mesh.py'))
mesh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mesh)
CLIENT = '01JB0000000000000000STAGEW'
CADDY = 'caddy:2.10-alpine@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d'
# GuDuu's number service and the key its blocks are signed with (live since 2026-12-25).
# Every domain install pins this key; --number-service and --number-authority override both.
NUMBER_SERVICE = 'https://numbers.guduu.co'
NUMBER_AUTHORITY = '6a6a017482e0cdaadf1ebe7a2a22aef277f1a0a94da4637fe01dedffe7157013'


def pinned(service):
    source = (ROOT / 'distro/dev/docker-compose.yml').read_text()
    match = re.search(r'^  ' + service + r':\n(?:    <<: \*restart\n)?    image: (\S+@sha256:[a-f0-9]{64})$', source, re.M)
    if not match:
        raise ValueError('Pinned service image unavailable: ' + service)
    return match[1]


def write(path, value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    bootstrap._write(path, value)


def domain_name(value):
    """The exact domain the node is served at; it also becomes the permanent Matrix server name."""
    value = value.strip().lower().rstrip('.') if isinstance(value, str) else ''
    # The last label must start with a letter, so an IP address is never taken for a domain.
    if not bootstrap._DOMAIN_RE.fullmatch(value) or len(value) > 180 or not value.rsplit('.', 1)[-1][:1].isalpha():
        raise ValueError('Use the domain this server is reached at, for example chat.example.com')
    return value


def https_port(value):
    """The port HTTPS is served on: 443, or another one when the line blocks 443."""
    if type(value) is not int or not 1 <= value <= 65535 or value == 80:
        raise ValueError('Use a port from 1 to 65535 other than 80, for example 8448')
    return value


def number_settings(service, authority):
    """GuDuu's number service: an https URL and the hex key its blocks must be signed with."""
    if service is None and authority is None:
        return None
    service = service.strip().lower() if isinstance(service, str) else service
    if (not isinstance(service, str) or not re.fullmatch(r'https://[a-z0-9.-]+(:[0-9]{1,5})?/?', service)
            or not isinstance(authority, str) or not re.fullmatch('[0-9a-f]{64}', authority)):
        raise ValueError('Give the number service as https://name together with its 64-character signing key')
    return {'service': service.rstrip('/'), 'authority': authority}


def generate(directory, domain, federation_mode='off', servers=(), port=443, dns=None, dns_token=None,
             network=None, network_key=None, numbers=None):
    """A node on a domain: HTTPS with a public certificate that Caddy obtains and renews.
    On 443 by default, where ports 80 or 443 answer the certificate challenge. A home line
    that blocks them uses another port and a DNS provider's API for the challenge. The
    domain is also the Matrix server name, which cannot change later. Federation is off
    unless chosen.

    network puts the node in a private network when nothing outside can reach it:
    {'server': URL} runs a network client that joins with network_key; {'existing': True}
    uses the network this computer is already in. Its certificate needs the DNS challenge.

    numbers ({'service', 'authority'}) lets the node ask GuDuu for blocks of GuDuu numbers."""
    domain = domain_name(domain)
    port = https_port(port)
    if (dns is None) != (dns_token is None) or (dns is not None and dns not in personal.DNS_PROVIDERS):
        raise ValueError('Choose a supported DNS provider together with its token file')
    if network is not None:
        if not dns:
            raise ValueError('A server in a private network needs --dns-provider: nothing outside the network can answer the certificate challenge')
        if network == {'existing': True} and network_key is None:
            pass
        elif isinstance(network, dict) and set(network) == {'server'} and network_key is not None:
            network = {'server': mesh.server_url(network['server'])}
            network_key = mesh.auth_key(network_key.encode())
        else:
            raise ValueError('Give the coordination server with its key, or use the network this computer is already in')
    elif network_key is not None:
        raise ValueError('A network key needs the coordination server')
    config = federation.settings(federation_mode, servers, (), domain)
    numbers = number_settings(**numbers) if numbers else None
    return _single_address(directory, domain, own_authority=False, federation_config=config,
                           port=port, dns=dns, dns_token=dns_token, network=network, network_key=network_key,
                           numbers=numbers)[0]


def generate_address(directory, host):
    """An IP-only node: HTTPS on 443 with this node's own certificate authority, for the
    local network. Its Matrix server name is the address, so it can never federate."""
    return _single_address(directory, personal.address(host), own_authority=True,
                           federation_config=federation.settings('off'))


def _single_address(directory, host, own_authority, federation_config, port=443, dns=None, dns_token=None,
                    network=None, network_key=None, numbers=None):
    """Laid out like GuDuu's own service so the Apps work unchanged: authentication
    under /auth/, identity at the root, Matrix and the personal service on the same
    origin, no web shell."""
    state = Path(directory)
    if not state.is_absolute() or state.exists() or state.is_symlink() or any(c in str(state) for c in '\r\n$'):
        raise ValueError('Use a new absolute directory; existing installations are never overwritten')
    state.mkdir(mode=0o700, parents=False)
    secrets_dir = state / 'secrets'; secrets_dir.mkdir(mode=0o700)
    for name in ('synapse-data', 'signing', 'files', 'pg-init'):
        (state / name).mkdir(mode=0o700)
    # Postgres reads its init script as its own user; the script holds no secrets.
    os.chmod(state / 'pg-init', 0o755)
    project = 'guduu-private-' + hashlib.sha256(str(state).encode()).hexdigest()[:12]
    values = bootstrap._generate(secrets_dir)
    placeholder = 'selfhost.invalid'
    values['DOMAIN'] = placeholder
    node = 'https://' + host + ('' if port == 443 else ':%d' % port)
    identity = node
    auth = node + '/auth/'
    fingerprint = personal.create_tls(state, host, bootstrap._write) if own_authority else None
    mas = bootstrap._render((ROOT / 'distro/staging/templates/mas.yaml').read_text(), values)
    # Native Apps register themselves. Node discovery still needs one fixed client, so the
    # node's own origin holds it.
    mas = (mas.replace(f'https://auth.{placeholder}/', auth).replace(f'matrix.{placeholder}', host)
           .replace(f'https://id.{placeholder}', identity).replace(f'https://app.{placeholder}', node))
    # Served under /auth/ as on GuDuu's own service.
    mas = mas.replace('    - name: web\n      resources:', '    - name: web\n      prefix: /auth\n      resources:', 1)
    if 'prefix: /auth' not in mas:
        raise ValueError('Unexpected authentication template')
    if placeholder in mas:
        raise ValueError('Unrendered authentication address')
    write(state / 'mas.yaml', mas)
    synapse = bootstrap._render((ROOT / 'distro/staging/templates/homeserver.yaml').read_text(), values)
    synapse = (synapse.replace(f'https://matrix.{placeholder}/', node + '/').replace(f'matrix.{placeholder}', host)
               .replace('endpoint: http://mas:8080/', 'endpoint: http://mas:8080/auth/'))
    if 'http://mas:8080/auth/' not in synapse:
        raise ValueError('Unexpected homeserver template')
    if placeholder in synapse:
        raise ValueError('Unrendered homeserver address')
    if network:
        synapse = mesh.homeserver(synapse)
    write(state / 'homeserver.yaml', synapse)
    # Federation settings and the room guard; off unless the owner chose otherwise.
    federation.install(state, federation_config, bootstrap._write, None if own_authority else host)
    write(state / 'synapse.log.config', (ROOT / 'distro/staging/templates/synapse.log.config').read_text())
    for path in (ROOT / 'distro/dev/pg-init').iterdir():
        if path.is_file():
            shutil.copyfile(path, state / 'pg-init' / path.name)
            os.chmod(state / 'pg-init' / path.name, 0o755)
    write(state / 'postgres.env', '\n'.join(f'{name}={values[name]}' for name in
          ('POSTGRES_PASSWORD','SYNAPSE_DB_PASSWORD','MAS_DB_PASSWORD','IDENTITY_DB_PASSWORD')) + '\n')
    write(state / 'identity.json', {
        'issuer': identity, 'server_name': host, 'master_key_path': '/state/secrets/identity_master.key',
        'master_key_version': 1, 'signing_key_path': '/state/secrets/identity_signing.pem',
        'client_id': 'mas', 'client_secret_path': '/state/secrets/identity_client.secret',
        'redirect_uris': [auth + 'upstream/callback/' + bootstrap.PROVIDER_ID],
        'database_url_path': '/state/secrets/identity_db.url', 'smtp_config_path': '/state/secrets/smtp.json',
        'web_client_url': node, 'trusted_proxy_count': 1,
        # Same paths as GuDuu's own service; the App reads the sign-in page there.
        'identity_login_path': '/identity/login', 'identity_static_path': '/identity-static',
        'personal_workspace': {'matrix_url': node, 'namespace': 'private-' + host.replace('.', '-'),
                               'personal_origin': 'http://personal-api:%d' % personal.PERSONAL_PORT,
                               'number_source': 'guduu' if numbers else 'local'},
        'node_discovery': {'version':1, 'node_id':'private-' + hashlib.sha256(host.encode()).hexdigest()[:24], 'name': host[:80],
            'origin':node, 'homeserver':node, 'authorization_origin':node, 'identity_origin':identity,
            'oauth_clients': {node: CLIENT}, 'capabilities':['matrix','workspace'], 'applications':[]}})
    number_key = None
    if numbers:
        # The node's own key for asking GuDuu for numbers; only its public half is served.
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.generate()
        bootstrap._write(secrets_dir / 'number_node.key', key.private_bytes_raw())
        number_key = key.public_key().public_bytes_raw().hex()
        write(state / 'numbers.json', {**numbers, 'node': host, 'node_key_path': '/state/secrets/number_node.key',
                                       'database_url_path': '/state/secrets/identity_db.url',
                                       'status_path': '/state/numbers-status.json'})
    write(state / 'Caddyfile', personal.caddy(host, node, own_authority, port, dns, number_key))
    uid = f'{os.getuid()}:{os.getgid()}'
    mount = str(state) + ':/state'
    if own_authority:
        # Services reach the node at its own address and trust its authority.
        local = lambda service: personal.trust(service, state)
    else:
        # Services reach the public domain through this machine's gateway (hairpin).
        local = lambda service: {**service, 'extra_hosts': [*service.get('extra_hosts', []), host + ':host-gateway']}
    identity_service = local({'image':project + '-identity:local', 'user':uid, 'environment':{'GUDUU_IDENTITY_CONFIG':'/state/identity.json'}, 'volumes':[mount], 'depends_on':{'postgres':{'condition':'service_healthy'}}})
    services = {
        'postgres': {'image':pinned('postgres'), 'env_file':[str(state / 'postgres.env')], 'volumes':[str(state / 'pg-init')+':/docker-entrypoint-initdb.d:ro','pgdata:/var/lib/postgresql/data'], 'healthcheck':{'test':['CMD-SHELL','pg_isready -h 127.0.0.1 -U postgres'],'interval':'5s','timeout':'5s','retries':30}},
        'identity-schema': {**identity_service, 'build':{'context':str(ROOT),'dockerfile':'distro/identity/Dockerfile'}, 'command':['python','-m','guduu_node_identity.serve','--install-schema','--install-federation-schema']},
        'identity': {**identity_service, 'depends_on':{'identity-schema':{'condition':'service_completed_successfully'}}},
        # init: the refill loop is a plain Python process, which as process 1 ignores the stop
        # signal, so without an init process every stop or restart waits 10 seconds for a kill.
        **({'numbers': {**identity_service, 'init': True, 'command': ['python', '-m', 'guduu_node_identity.number_refill', '--config', '/state/numbers.json'],
                        'depends_on': {'identity-schema': {'condition': 'service_completed_successfully'}}}} if numbers else {}),
        'mas': local({'image':project + '-mas:local','build':{'context':str(state/'mas-build'),'dockerfile':'distro/staging/mas-locales/Dockerfile','args':{'GUDUU_IDENTITY_ORIGIN':identity}},'user':uid,'environment':{'MAS_CONFIG':'/state/mas.yaml'},'command':['server'],'volumes':[mount+':ro'],'depends_on':{'postgres':{'condition':'service_healthy'}}}),
        'synapse': local({'image':pinned('synapse'),'entrypoint':['python','/state/modules/synapse_runner.py'],'environment':{'SYNAPSE_CONFIG_PATH':'/state/homeserver.yaml','PYTHONPATH':'/state/modules','UID':str(os.getuid()),'GID':str(os.getgid())},'volumes':[mount+':ro',str(state/'synapse-data')+':/data'],'depends_on':{'postgres':{'condition':'service_healthy'}}}),
        'caddy': {'image':CADDY,
                  'ports':['443:443'] if own_authority else [*([] if dns else ['80:80']), '%d:%d' % (port, port)],
                  'volumes':[str(state/'Caddyfile')+':/etc/caddy/Caddyfile:ro', *([str(state/'tls')+':/tls:ro'] if own_authority else []),'caddydata:/data','caddyconfig:/config'],
                  'depends_on':{'identity':{'condition':'service_started'},'mas':{'condition':'service_started'},'synapse':{'condition':'service_started'},'personal-api':{'condition':'service_started'}}}}
    if dns:
        # Caddy with the provider's module; the token stays in an owner-only env file.
        (state / 'caddy-build').mkdir(mode=0o700)
        write(state / 'caddy-build/Dockerfile', personal.caddy_build(CADDY, dns))
        write(secrets_dir / 'dns.env', personal.DNS_TOKEN + '=' + dns_token + '\n')
        services['caddy'] = {**services['caddy'], 'image': project + '-caddy:local',
                             'build': {'context': str(state / 'caddy-build')},
                             'env_file': [str(secrets_dir / 'dns.env')]}
    if network and 'server' in network:
        # The key is only used to join; the client keeps its own identity in mesh/.
        (state / 'mesh').mkdir(mode=0o700)
        write(secrets_dir / 'mesh.env', 'TS_AUTHKEY=' + network_key + '\n')
        services['mesh'] = mesh.service(state, network['server'], mesh.hostname(host))
    for name, service in personal.services(state, project, ROOT, node, host, uid, bootstrap._write).items():
        services[name] = local(service)
    # The setup page may only leave a federation request; the offline helper applies it.
    requests = str(state / federation.REQUESTS)
    api = services['personal-api']
    api['volumes'] = [*api['volumes'], requests + ':/federation']
    api['environment'] = {**api['environment'], 'PERSONAL_FEDERATION_DIR': '/federation'}
    if not own_authority:
        services['federation-agent'] = {
            'image': project + '-personal:local', 'user': uid, 'network_mode': 'none',
            'volumes': [mount], 'command': ['python', '/state/modules/federation.py', '--agent', '--directory', '/state'],
            'depends_on': {'personal-install': {'condition': 'service_completed_successfully'}}}
    for name, service in services.items():
        if name not in ('identity-schema','personal-install'):
            service['restart'] = 'unless-stopped'
    write(state/'compose.json', {'name':project,'services':services,'volumes':{x:{} for x in ('pgdata','caddydata','caddyconfig')}})
    if own_authority:
        write(state/'installation.json', {'version':1,'address':host,'node':node,'identity':identity,'fingerprint':fingerprint,'project':project})
    else:
        # Version 2: the single-address domain layout. Version 1 domain installs used separate names.
        write(state/'installation.json', {'version':2,'domain':host,'node':node,'identity':identity,'project':project,
                                          **({'port':port} if port != 443 else {}), **({'dns':dns} if dns else {}),
                                          **({'network':network} if network else {}),
                                          **({'numbers': number_key} if number_key else {})})
    return state, fingerprint


def prepare_mas(state):
    """Freeze an allowlisted build context; never replace existing source offers."""
    target = state / 'mas-build'
    if target.exists() or target.is_symlink():
        # Reusing a generated installation is not an implicit source upgrade.
        if target.is_symlink() or not target.is_dir():
            raise ValueError('The sign-in build directory must be a real directory')
        index = target / '_legal/source.json'
        data = json.loads(index.read_text())
        digest = data.get('sha256', '')
        if not re.fullmatch('[a-f0-9]{64}', digest) or data.get('file') != 'source-' + digest + '.tar.gz':
            raise ValueError('Invalid sign-in source record')
        archive = target / '_legal' / data['file']
        if archive.is_symlink() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError('The sign-in source archive failed verification')
        return
    # Failed downloads/preparation never leave a reusable partial build directory.
    with tempfile.TemporaryDirectory(prefix='.mas-prepare-', dir=state) as temporary:
        candidate = Path(temporary) / 'context'
        subprocess.run([sys.executable, str(ROOT/'distro/staging/mas-locales/compliance/prepare.py'),
                        '--root', str(ROOT), '--output', str(candidate),
                        '--archive-store', str(state/'source-archives')], check=True)
        candidate.rename(target)


def main():
    if os.name == 'nt':
        raise SystemExit('On Windows, run this inside WSL2 (for example Ubuntu) with Docker Desktop\'s WSL integration turned on.')
    parser = argparse.ArgumentParser(description='GuDuu private node setup (Linux, Mac, or Windows with WSL2; Docker)')
    parser.add_argument('--directory', required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--domain')
    target.add_argument('--address', help='IPv4 address only: HTTPS with this node\'s own certificate authority')
    parser.add_argument('--start', action='store_true')
    parser.add_argument('--smtp-config', help='Existing owner-only SMTP configuration file')
    parser.add_argument('--federation', choices=federation.MODES, default='off',
                        help='Matrix federation for a domain install: off (default), allowlist or open')
    parser.add_argument('--federate-with', action='append', default=[], help='A server for --federation allowlist (repeatable)')
    parser.add_argument('--port', type=int, default=443,
                        help='HTTPS port for a domain install when the line blocks 443 (8448 also works for federation)')
    parser.add_argument('--dns-provider', choices=sorted(personal.DNS_PROVIDERS),
                        help='Obtain the certificate through this DNS provider\'s API instead of ports 80/443')
    parser.add_argument('--dns-token-file', help='Owner-only file (mode 0600) holding the DNS provider API token')
    parser.add_argument('--mesh-server', help='Join a private network through this coordination server (https://...) '
                        'when the internet cannot reach this computer; needs --dns-provider')
    parser.add_argument('--mesh-key-file', help='Owner-only file (mode 0600) holding a one-time key from the coordination server')
    parser.add_argument('--number-service', default=NUMBER_SERVICE,
                        help='GuDuu\'s number service (https://...) that gives this server blocks of GuDuu numbers')
    parser.add_argument('--number-authority', default=NUMBER_AUTHORITY,
                        help='The 64-character key the number service signs blocks with')
    parser.add_argument('--mesh-existing', action='store_true',
                        help='This computer already runs a Tailscale client in the private network; use it')
    args = parser.parse_args()
    if args.address:
        return main_address(args)
    return main_domain(args)


def existing(state, key, value, version, port=443, dns=None, network=None):
    info = state.lstat()
    if not state.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The installation directory must be a private real directory you own')
    saved = json.loads((state/'installation.json').read_text())
    if saved.get('version') != version or saved.get(key) != value:
        raise SystemExit('The installation directory does not match this address')
    if saved.get('port', 443) != port or saved.get('dns') != dns:
        raise SystemExit('The installation directory was generated with another port or certificate method')
    if (saved.get('network') or {}).keys() != (network or {}).keys():
        raise SystemExit('The installation directory was generated with another private network setting')
    return saved


COMPOSE_MISSING = ('Docker Compose v2 (docker compose) is missing. On a Mac with Homebrew, install docker-compose and add '
                   '"cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"] to ~/.docker/config.json.')


def start(state):
    if shutil.which('docker') is None:
        raise SystemExit('Install Docker and docker compose first')
    if subprocess.run(['docker','compose','version'],capture_output=True).returncode:
        raise SystemExit(COMPOSE_MISSING)
    if not (state/'secrets/smtp.json').is_file():
        raise SystemExit('No mail service is configured yet; once it is, start with the generated compose.json.')
    prepare_mas(state)
    subprocess.run(['docker','compose','-f',str(state/'compose.json'),'config','--quiet'],check=True)
    subprocess.run(['docker','compose','-f',str(state/'compose.json'),'up','-d','--build'],check=True)


def read_private(source, what):
    src = Path(source)
    info = src.lstat()
    if not src.is_absolute() or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The ' + what + ' must be a regular file you own with mode 0600')
    return src.read_bytes()[:16385]


def main_domain(args):
    try:
        domain = domain_name(args.domain)
        port = https_port(args.port)
    except ValueError as error:
        raise SystemExit(str(error))
    if (args.dns_provider is None) != (args.dns_token_file is None):
        raise SystemExit('Give --dns-provider and --dns-token-file together')
    if args.mesh_existing and (args.mesh_server or args.mesh_key_file):
        raise SystemExit('Use --mesh-existing, or --mesh-server with --mesh-key-file, not both')
    if (args.mesh_server is None) != (args.mesh_key_file is None):
        raise SystemExit('Give --mesh-server and --mesh-key-file together')
    network = {'existing': True} if args.mesh_existing else {'server': args.mesh_server} if args.mesh_server else None
    state = Path(args.directory)
    if args.start and state.exists():
        network = existing(state, 'domain', domain, 2, port, args.dns_provider, network).get('network')
    else:
        try:
            token = key = None
            if args.dns_provider:
                token = personal.dns_token(read_private(args.dns_token_file, 'DNS token file'))
            if args.mesh_key_file:
                key = read_private(args.mesh_key_file, 'network key file').decode('ascii', 'replace')
            numbers = number_settings(args.number_service, args.number_authority)
            state = generate(args.directory, domain, args.federation, args.federate_with, port, args.dns_provider, token,
                             network, key, numbers)
            network = json.loads((state / 'installation.json').read_text()).get('network')
        except ValueError as error:
            raise SystemExit(str(error))
    if args.smtp_config:
        install_smtp(state, args.smtp_config)
    address = domain if port == 443 else domain + ':' + str(port)
    if network:
        print('Configuration generated for a private network: only devices in it can reach ' + domain + '.')
        print('Point the A record for ' + domain + ' at this server\'s address in the network (100.x.y.z; shown after it starts). '
              'The certificate is obtained through ' + args.dns_provider + '\'s API, so no port has to be open to the internet.')
        print('Phones and computers join with the Tailscale app: in its settings choose a custom coordination server' +
              (' and enter ' + network['server'] if 'server' in network else '') + '.')
        print('Only servers in the same network can federate with this one; use --federation allowlist with their names.')
    elif args.dns_provider:
        print('Configuration generated. Point ' + domain + ' at this machine\'s public address and let TCP port ' + str(port) + ' in.')
        print('The certificate is obtained through ' + args.dns_provider + '\'s API (a DNS record) and renewed automatically; ports 80 and 443 are not needed.')
    elif port == 443:
        print('Configuration generated. Point ' + domain + ' at this machine\'s public address and open ports 80 and 443.')
        print('The certificate is obtained on first use and renewed automatically (port 80 or 443 answers the challenge).')
    else:
        print('Configuration generated. Point ' + domain + ' at this machine\'s public address and open ports 80 and ' + str(port) + '.')
        print('The certificate is obtained on first use and renewed automatically (port 80 answers the challenge); if port 80 is blocked too, use --dns-provider.')
    number_key = json.loads((state / 'installation.json').read_text()).get('numbers')
    if not number_key:
        print('GuDuu numbers are not set up: without them people cannot add friends or start chats. '
              'Install with --number-service and --number-authority once GuDuu\'s number service is available.')
    elif network:
        print('GuDuu numbers: GuDuu cannot reach a server in a private network, so prove the name with a DNS TXT record:')
        print('  _guduu-number-key.' + domain + '  TXT  "guduu-number-key=' + number_key + '"')
        print('The server asks GuDuu for numbers by itself; until the record is in place it keeps retrying.')
    else:
        print('GuDuu numbers: the server asks GuDuu for blocks of numbers by itself; only counts are sent, never who registered.')
    if port != 443:
        # Federation can be turned on later, so say now how other servers will find it.
        print(federation_route(domain, port))
    print('The server name is ' + domain + ' and cannot be changed later; accounts look like @name:' + domain + '.')
    print('Sign-in codes are sent with the mail settings in the private secrets/smtp.json; without them nobody can sign in.')
    print('Back up the installation directory (including secrets/ and the signing keys) and the database; without the signing key other servers can no longer recognise this one, and GuDuu gives no numbers to a new installation with the same name.')
    print('Federation with other servers: ' + json.loads((state/'federation.json').read_text())['mode'] +
          '; change it later in the App\'s Server settings, on the setup page or with distro/private-node/federation.py.')
    if args.start:
        doctor_spec = importlib.util.spec_from_file_location('private_node_doctor', Path(__file__).with_name('doctor.py'))
        doctor = importlib.util.module_from_spec(doctor_spec)
        doctor_spec.loader.exec_module(doctor)
        report = doctor.diagnose(str(state), domain, port=port)
        if not report['ready']:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            raise SystemExit('Preflight checks failed; fix the listed items, then start again.')
        start(state)
        if network:
            print(network_address(state, domain, network))
    print('')
    print('In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: ' + address)
    if args.start:
        print_setup_link(state)


def network_address(state, domain, network, wait=90):
    """After starting: this server's address in the private network and the A record it needs."""
    if 'server' not in network:
        return ('Point the A record for ' + domain + ' at this computer\'s address in the network '
                '(run: tailscale ip -4).')
    for _ in range(wait // 3):
        found = mesh.status(state / 'compose.json')
        if found['joined'] and found['address']:
            return 'Joined the private network. Point the A record for ' + domain + ' at ' + found['address'] + '.'
        time.sleep(3)
    return ('The server has not joined the private network yet. Check the coordination server address and that the key '
            'is unused and not expired; the network client\'s log is in: docker compose -f ' + str(state / 'compose.json') + ' logs mesh')


def federation_route(domain, port):
    """How other servers find a node that is not on 443 (no delegation can be served there)."""
    if port == 8448:
        return 'Other servers reach ' + domain + ' on port 8448 by default; no extra DNS record is needed for federation.'
    return ('For federation, add a DNS SRV record _matrix-fed._tcp.' + domain + ' with port ' + str(port) +
            ' and target ' + domain + '. (or use --port 8448, which other servers try by default).')


def install_smtp(state, source):
    src = Path(source)
    info = src.lstat()
    if not src.is_absolute() or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The mail configuration must be a regular file you own with mode 0600')
    if (state/'secrets/smtp.json').exists():
        raise SystemExit('A mail configuration already exists; it was not overwritten')
    raw = src.read_bytes()
    if len(raw) > 16384 or not isinstance(json.loads(raw), dict):
        raise SystemExit('Invalid mail configuration')
    bootstrap._write(state/'secrets/smtp.json', raw)


def print_setup_link(state):
    """The single-use App setup code and web setup link (both valid 30 minutes)."""
    command = ['docker','compose','-f',str(state/'compose.json'),'exec','-T','personal-api','python','-c','import app; app.setup_code()']
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    try:
        value = json.loads(result.stdout.strip().splitlines()[-1]) if not result.returncode else None
    except (IndexError, ValueError):
        value = None
    if not isinstance(value, dict) or not value.get('code'):
        print('The setup code is not available yet; once the services are up, run:', ' '.join(command[:-1]), repr(command[-1]))
        return
    print('')
    print('Set up this server in the GuDuu App: sign in, then enter this setup code (single use, valid for 30 minutes):')
    print('    ' + value['code'])
    print('The account that enters it becomes this server\'s administrator.')
    print('Without the App, use the setup page instead (single use, valid for 30 minutes): ' + value['link'])
    print('For a new code later, run on this machine:', ' '.join(command[:-1]), repr(command[-1]))


def main_address(args):
    if args.mesh_server or args.mesh_key_file or args.mesh_existing:
        raise SystemExit('A private network needs a domain: its address in the network gets an A record and a certificate.')
    if args.port != 443 or args.dns_provider or args.dns_token_file:
        raise SystemExit('An IP-only server uses port 443 with its own certificate; --port and --dns-provider need a domain.')
    if args.federation != 'off' or args.federate_with:
        raise SystemExit('A server installed with only an IP address cannot federate; its server name must be a domain.')
    state = Path(args.directory)
    try:
        host = personal.address(args.address)
    except ValueError as error:
        raise SystemExit(str(error))
    if args.start and state.exists():
        fingerprint = existing(state, 'address', host, 1)['fingerprint']
    else:
        try:
            state, fingerprint = generate_address(args.directory, host)
        except ValueError as error:
            raise SystemExit(str(error))
    if args.smtp_config:
        install_smtp(state, args.smtp_config)
    print('Configuration generated. Let other devices reach port 443 on ' + host + '.')
    print('A server with only an IP address suits a local network and cannot federate; install with a domain for that.')
    print('Configure the sign-in code mail service in the private secrets/smtp.json; without it nobody can sign in.')
    if args.start:
        start(state)
    print('')
    print('In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: ' + host)
    print('The App shows the server certificate fingerprint on first connection; check that it matches:')
    print(fingerprint)
    if args.start:
        print_setup_link(state)


if __name__ == '__main__':
    main()
