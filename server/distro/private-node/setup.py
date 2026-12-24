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
CLIENT = '01JB0000000000000000STAGEW'
CADDY = 'caddy:2.10-alpine@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d'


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


def generate(directory, domain, federation_mode='off', servers=()):
    """A node on a domain: HTTPS on 443 with a public certificate that Caddy obtains and
    renews (port 80 answers the certificate challenge). The domain is also the Matrix
    server name, which cannot change later. Federation is off unless chosen."""
    domain = domain_name(domain)
    config = federation.settings(federation_mode, servers, (), domain)
    return _single_address(directory, domain, own_authority=False, federation_config=config)[0]


def generate_address(directory, host):
    """An IP-only node: HTTPS on 443 with this node's own certificate authority, for the
    local network. Its Matrix server name is the address, so it can never federate."""
    return _single_address(directory, personal.address(host), own_authority=True,
                           federation_config=federation.settings('off'))


def _single_address(directory, host, own_authority, federation_config):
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
    node = 'https://' + host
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
                               'personal_origin': 'http://personal-api:%d' % personal.PERSONAL_PORT},
        'node_discovery': {'version':1, 'node_id':'private-' + hashlib.sha256(host.encode()).hexdigest()[:24], 'name': host[:80],
            'origin':node, 'homeserver':node, 'authorization_origin':node, 'identity_origin':identity,
            'oauth_clients': {node: CLIENT}, 'capabilities':['matrix','workspace'], 'applications':[]}})
    write(state / 'Caddyfile', personal.caddy(host, node, own_authority))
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
        'mas': local({'image':project + '-mas:local','build':{'context':str(state/'mas-build'),'dockerfile':'distro/staging/mas-locales/Dockerfile','args':{'GUDUU_IDENTITY_ORIGIN':identity}},'user':uid,'environment':{'MAS_CONFIG':'/state/mas.yaml'},'command':['server'],'volumes':[mount+':ro'],'depends_on':{'postgres':{'condition':'service_healthy'}}}),
        'synapse': local({'image':pinned('synapse'),'entrypoint':['python','/state/modules/synapse_runner.py'],'environment':{'SYNAPSE_CONFIG_PATH':'/state/homeserver.yaml','PYTHONPATH':'/state/modules','UID':str(os.getuid()),'GID':str(os.getgid())},'volumes':[mount+':ro',str(state/'synapse-data')+':/data'],'depends_on':{'postgres':{'condition':'service_healthy'}}}),
        'caddy': {'image':CADDY,
                  'ports':['443:443'] if own_authority else ['80:80','443:443'],
                  'volumes':[str(state/'Caddyfile')+':/etc/caddy/Caddyfile:ro', *([str(state/'tls')+':/tls:ro'] if own_authority else []),'caddydata:/data','caddyconfig:/config'],
                  'depends_on':{'identity':{'condition':'service_started'},'mas':{'condition':'service_started'},'synapse':{'condition':'service_started'},'personal-api':{'condition':'service_started'}}}}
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
        write(state/'installation.json', {'version':2,'domain':host,'node':node,'identity':identity,'project':project})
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
    parser = argparse.ArgumentParser(description='GuDuu private node setup (Linux / Mac Docker)')
    parser.add_argument('--directory', required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--domain')
    target.add_argument('--address', help='IPv4 address only: HTTPS with this node\'s own certificate authority')
    parser.add_argument('--start', action='store_true')
    parser.add_argument('--smtp-config', help='Existing owner-only SMTP configuration file')
    parser.add_argument('--federation', choices=federation.MODES, default='off',
                        help='Matrix federation for a domain install: off (default), allowlist or open')
    parser.add_argument('--federate-with', action='append', default=[], help='A server for --federation allowlist (repeatable)')
    args = parser.parse_args()
    if args.address:
        return main_address(args)
    return main_domain(args)


def existing(state, key, value, version):
    info = state.lstat()
    if not state.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise SystemExit('The installation directory must be a private real directory you own')
    saved = json.loads((state/'installation.json').read_text())
    if saved.get('version') != version or saved.get(key) != value:
        raise SystemExit('The installation directory does not match this address')
    return saved


def start(state):
    if shutil.which('docker') is None:
        raise SystemExit('Install Docker and docker compose first')
    if not (state/'secrets/smtp.json').is_file():
        raise SystemExit('No mail service is configured yet; once it is, start with the generated compose.json.')
    prepare_mas(state)
    subprocess.run(['docker','compose','-f',str(state/'compose.json'),'config','--quiet'],check=True)
    subprocess.run(['docker','compose','-f',str(state/'compose.json'),'up','-d','--build'],check=True)


def main_domain(args):
    try:
        domain = domain_name(args.domain)
    except ValueError as error:
        raise SystemExit(str(error))
    state = Path(args.directory)
    if args.start and state.exists():
        existing(state, 'domain', domain, 2)
    else:
        try:
            state = generate(args.directory, domain, args.federation, args.federate_with)
        except ValueError as error:
            raise SystemExit(str(error))
    if args.smtp_config:
        install_smtp(state, args.smtp_config)
    print('Configuration generated. Point ' + domain + ' at this machine\'s public address and open ports 80 and 443.')
    print('The certificate is obtained on first use and renewed automatically (port 80 answers the challenge).')
    print('The server name is ' + domain + ' and cannot be changed later; accounts look like @name:' + domain + '.')
    print('Configure the sign-in code mail service in the private secrets/smtp.json; without it nobody can sign in.')
    print('Back up the installation directory (including secrets/ and the signing keys) and the database; without the signing key other servers can no longer recognise this one.')
    print('Federation with other servers: ' + json.loads((state/'federation.json').read_text())['mode'] +
          '; change it later on the setup page or with distro/private-node/federation.py.')
    if args.start:
        doctor_spec = importlib.util.spec_from_file_location('private_node_doctor', Path(__file__).with_name('doctor.py'))
        doctor = importlib.util.module_from_spec(doctor_spec)
        doctor_spec.loader.exec_module(doctor)
        report = doctor.diagnose(str(state), domain)
        if not report['ready']:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            raise SystemExit('Preflight checks failed; fix the listed items, then start again.')
        start(state)
    print('')
    print('In the GuDuu App sign-in screen choose "Connect to your own server" and enter: ' + domain)
    if args.start:
        print_setup_link(state)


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
    """The single-use link to the node's model-provider page (valid 30 minutes)."""
    command = ['docker','compose','-f',str(state/'compose.json'),'exec','-T','personal-api','python','-c','import app; app.setup_link()']
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if result.returncode:
        print('The setup link is not available yet; once the services are up, run:', ' '.join(command[:-1]), repr(command[-1]))
        return
    print('Model provider setup page (single use, valid for 30 minutes): ' + result.stdout.strip())
    print('To change it later, run on this machine:', ' '.join(command[:-1]), repr(command[-1]))


def main_address(args):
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
    print('In the GuDuu App sign-in screen choose "Connect to your own server" and enter: ' + host)
    print('The App shows the server certificate fingerprint on first connection; check that it matches:')
    print(fingerprint)
    if args.start:
        print_setup_link(state)


if __name__ == '__main__':
    main()
