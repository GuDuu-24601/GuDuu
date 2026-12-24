# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-only BC-03.2 provisioner; no listener, model call, or human token.

Run --once from the explicitly installed request-processing timer. Never mount its configuration,
Docker socket, MAS access, or root identity keys in the personal HTTP service.
Unknown registration/issuance outcomes require operator reconciliation.
"""
import argparse
import fcntl
import json
import os
import re
import subprocess
import time
from pathlib import Path

from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

# The node runs this file from its operator directory next to a copy of the queue module
# (distro/business-node/bundle.py), outside the personal service and its package.
try:
    from guduu_personal.channel import main_identity_queue as queue
    from guduu_personal.privacy import privacy_mode
except ModuleNotFoundError as missing:
    if not (missing.name or '').startswith('guduu_personal'):
        raise
    import importlib.util
    import sys
    _spec = importlib.util.spec_from_file_location(
        'main_identity_queue', Path(__file__).resolve().with_name('main_identity_queue.py'))
    queue = sys.modules.get(_spec.name)  # An operator tool may already hold the same copy.
    if queue is None or Path(queue.__file__).resolve() != Path(_spec.origin):
        queue = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(queue)
        sys.modules[_spec.name] = queue

    class privacy_mode:
        """Outside a privacy-managed container, privacy_mode reads the same variable."""
        @staticmethod
        def setting(name):
            return os.environ.get(name, '0')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Uncertain(Exception):
    pass


def command(prefix, arguments=(), stdin=None):
    if type(prefix) is not list or not prefix or any(type(v) is not str or not v for v in prefix):
        raise ValueError('INVALID_OPERATOR_COMMAND')
    try:
        if privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY')!='0':raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
        result = subprocess.run([*prefix, *arguments], input=stdin, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90, check=False,
            env={**os.environ, 'NO_COLOR': '1'})
        if result.returncode or len(result.stdout) + len(result.stderr) > 65536:
            raise Uncertain()
        return result.stdout + result.stderr
    except Exception:
        # No command output or credentials in exceptions/logs.
        raise Uncertain() from None


def identity_code(controller, server, address=None):
    # This runs in the existing identity runtime, against its own configured DB.
    # Schema must be installed explicitly, never by a user's request.
    code = '''import json, os
from pathlib import Path
from guduu_node_identity.serve import engine_from_config
from guduu_node_identity.agents import AgentIdentities
from guduu_identity import CustodialKeyring, load_master_key
c = json.loads(Path(os.environ['GUDUU_IDENTITY_CONFIG']).read_text())
assert c['server_name'] == SERVER
identity = AgentIdentities(engine_from_config(c), namespace='personal-main-channel-v1',
    issuer=c['server_name'], keyring=CustodialKeyring(load_master_key(c['master_key_path']), c['master_key_version']))
print(json.dumps(identity.provision(CONTROLLER)))
'''
    if address is not None:
        code = code.replace('print(json.dumps(identity.provision(CONTROLLER)))',
            "with identity.engine.connect() as conn:\n    identity._person(conn, CONTROLLER)\n    identity._owned(conn, CONTROLLER, ADDRESS)\nprint(json.dumps({'active': True}))")
        code = code.replace('ADDRESS', repr(address))
    return code.replace('SERVER', repr(server)).replace('CONTROLLER', repr(controller))


def read_registry(path, server):
    if path.is_symlink() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('INVALID_REGISTRY')
    value = json.loads(path.read_text())
    rows = value.get('identities')
    if value.get('version') != 1 or type(rows) is not list:
        raise ValueError('INVALID_REGISTRY')
    owners, robots = set(), set()
    for row in rows:
        owner, robot = row.get('owner'), row.get('user_id')
        if (not queue.valid_owner(owner, server) or not queue.valid_owner(robot, server) or
                owner == robot or owner in owners or robot in robots or
                row.get('kind') != 'personal-main-ai' or type(row.get('access_token')) is not str or
                not row['access_token']):
            raise ValueError('INVALID_REGISTRY')
        owners.add(owner)
        robots.add(robot)
    if owners & robots:
        raise ValueError('INVALID_REGISTRY')
    return value


def verify_credential(config, robot, credential):
    """Verify the existing token in the operator-selected network namespace.

    The optional command receives source over stdin, never credentials in argv.
    This only reads whoami; it cannot register an identity or mint a token.
    """
    url = config['matrix_url'].rstrip('/') + '/_matrix/client/v3/account/whoami'
    prefix = config.get('matrix_python_command')
    if prefix is not None:
        code = ("import json\nfrom urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler\n"
                "class NoRedirect(HTTPRedirectHandler):\n def redirect_request(self, req, fp, code, msg, headers, newurl): return None\n"
                "request = Request(" + repr(url) + ", headers={'Authorization': 'Bearer ' + " + repr(credential) + "})\n"
                "with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=10) as response:\n"
                " who = json.loads(response.read(8192))\n"
                "print(json.dumps({'verified': who.get('user_id') == " + repr(robot) + " and not who.get('is_guest')}))\n")
        if json.loads(command(prefix, stdin=code)) != {'verified': True}:
            raise Uncertain()
    else:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        request = Request(url, headers={'Authorization': 'Bearer ' + credential})
        if privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY') != '0':
            raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
        with opener.open(request, timeout=10) as response:
            who = json.loads(response.read(8192))
            if who.get('user_id') != robot or who.get('is_guest'):
                raise Uncertain()


class NotProvisioned(Exception):
    """The homeserver does not know the registered account yet; nothing was issued."""


def homeserver_has(config, robot):
    """True once the homeserver serves the account's public profile, False while it is 404.

    MAS registers the account at once but creates it on the homeserver in a background job.
    Issuing a token before that fails when MAS creates the device. Only an unauthenticated
    profile read is made; any other answer is uncertain.
    """
    from urllib.parse import quote
    url = config['matrix_url'].rstrip('/') + '/_matrix/client/v3/profile/' + quote(robot, safe='@:')
    prefix = config.get('matrix_python_command')
    if prefix is not None:
        code = ("import json\nfrom urllib.error import HTTPError\n"
                "from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler\n"
                "class NoRedirect(HTTPRedirectHandler):\n def redirect_request(self, req, fp, code, msg, headers, newurl): return None\n"
                "try:\n"
                " with build_opener(ProxyHandler({}), NoRedirect()).open(Request(" + repr(url) + "), timeout=10) as response:\n"
                "  response.read(8192); status = response.status\n"
                "except HTTPError as error:\n"
                " status = error.code\n"
                "print(json.dumps({'status': status}))\n")
        status = json.loads(command(prefix, stdin=code)).get('status')
    else:
        if privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY') != '0':
            raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(Request(url), timeout=10) as response:
                response.read(8192)
                status = response.status
        except HTTPError as error:
            status = error.code
    if status not in (200, 404):
        raise Uncertain()
    return status == 200


def wait_for_homeserver(config, robot, attempts=8, pause=1.0):
    for attempt in range(attempts):
        if homeserver_has(config, robot):
            return
        if attempt + 1 < attempts:
            time.sleep(pause)
    raise NotProvisioned()


def run_one(config, key, path):
    document = queue.decode(key, path)
    owner, server, token = document.get('owner'), config['server'], document.get('id')
    if (document.get('version') != 1 or document.get('namespace') != queue.NAMESPACE or
            document.get('server') != server or not queue.valid_owner(owner, server) or
            token != queue.identifier(key, server, owner) or path.name != token + '.request.json'):
        raise ValueError('INVALID_REQUEST')
    status_path = path.with_name(token + '.status.json')
    journal = Path(config['state_directory']) / (token + '.json')
    registry_path = Path(config['registry'])

    def status(value):
        queue.atomic(status_path, queue.encode(key, {'id': token, 'state': value}))

    def save(value):
        queue.atomic(journal, value)

    # All publishers of this registry must use this one worker and lock.
    registry = read_registry(registry_path, server)
    existing = next((row for row in registry['identities'] if row['owner'] == owner), None)
    if existing:
        if journal.exists():
            previous = json.loads(journal.read_text())
            if previous.get('address') and existing['user_id'] != '@' + previous['address'] + ':' + server:
                status('needs_review')
                return
        status('ready')
        return
    if any(row['user_id'] == owner for row in registry['identities']):
        status('unavailable')
        return
    receipt = json.loads(journal.read_text()) if journal.exists() else {'stage': 'requested'}
    if receipt['stage'] in ('identity_pending', 'registration_pending', 'issuance_pending', 'ready'):
        status('needs_review')
        return  # Never reset or replay an uncertain upstream command.
    try:
        if receipt['stage'] == 'requested':
            receipt['stage'] = 'identity_pending'
            save(receipt)
            output = command(config['identity_python_command'], stdin=identity_code(owner[1:].split(':')[0], server))
            value = json.loads(output)
            address = value.get('address')
            if not queue.valid_owner('@' + str(address) + ':' + server, server) or value.get('status') != 'active':
                raise Uncertain()
            receipt.update(stage='identity_ready', address=address)
            save(receipt)
        address = receipt['address']
        if not queue.valid_owner('@' + address + ':' + server, server):
            raise Uncertain()
        # Recheck the human and existing AI before resuming a durable later stage.
        command(config['identity_python_command'], stdin=identity_code(owner[1:].split(':')[0], server, address))
        if receipt['stage'] == 'identity_ready':
            receipt['stage'] = 'registration_pending'
            save(receipt)
            command(config['mas_command'], ['manage', 'register-user', address, '--yes', '--no-admin'])
            receipt['stage'] = 'registered'
            save(receipt)
        if receipt['stage'] == 'registered':
            # Still 'registered' if the homeserver is slow: the next run tries again.
            wait_for_homeserver(config, '@' + address + ':' + server)
            receipt['stage'] = 'issuance_pending'
            save(receipt)
            output = command(config['mas_command'], ['manage', 'issue-compatibility-token', address])
            matches = re.findall(r'Compatibility token issued: ([A-Za-z0-9_-]{20,8192})(?=\s|$)', output)
            if len(matches) != 1:
                raise Uncertain()
            # Persist a captured token before network verification. A restart can
            # verify this same token, never mint a replacement for a lost reply.
            receipt.update(stage='credential_saved', access_token=matches[0])
            save(receipt)
        if receipt['stage'] != 'credential_saved':
            raise Uncertain()
        robot = '@' + address + ':' + server
        verify_credential(config, robot, receipt['access_token'])
        command(config['identity_python_command'], stdin=identity_code(owner[1:].split(':')[0], server, address))
        # Reload before publication. Existing owners/robots may never be replaced.
        registry = read_registry(registry_path, server)
        if any(row['owner'] == owner or row['user_id'] == robot for row in registry['identities']):
            raise Uncertain()
        registry['identities'].append({'owner': owner, 'user_id': robot,
            'kind': 'personal-main-ai', 'access_token': receipt['access_token']})
        old = registry_path.stat()
        queue.atomic(registry_path, registry)
        if os.geteuid() == 0:
            os.chown(registry_path, old.st_uid, old.st_gid)
        receipt = {'stage': 'ready', 'address': address}
        save(receipt)
        status('ready')
    except NotProvisioned:
        return  # Nothing was issued; the request stays pending for the next run.
    except Exception:
        status('needs_review')


def publish_bindings(config):
    """Write only which account is whose AI avatar, never a credential, for the homeserver's
    private-chat rules. Derived from the registry on every run, so a missed write heals."""
    target = config.get('public_bindings')
    if target is None:
        return
    target = Path(target)
    rows = read_registry(Path(config['registry']), config['server'])['identities']
    value = {'version': 1, 'owners': {row['user_id']: row['owner'] for row in rows}}
    if target.is_symlink():
        raise ValueError('INVALID_BINDINGS_PATH')
    if target.exists() and json.loads(target.read_text()) == value:
        return
    queue.atomic(target, value)
    os.chmod(target, 0o644)  # The homeserver runs as another account; nothing here is secret.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--once', action='store_true', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    config = json.loads(Path(args.config).read_text())
    root = Path(config['queue_directory'])
    state = Path(config['state_directory'])
    if root == state or not root.is_dir() or not state.is_dir():
        raise ValueError('PRIVATE_DIRECTORIES_REQUIRED')
    key = queue.key_from(config['queue_key'])
    with Path(config['registry']).with_name('provision.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Bounded cycle; skip terminal outcomes so old accounts cannot starve new ones.
        pending = []
        for path in sorted(root.glob('*.request.json')):
            status = path.with_name(path.name.replace('.request.json', '.status.json'))
            if status.exists() and queue.decode(key, status).get('state') in {'ready', 'needs_review', 'unavailable'}:
                continue
            pending.append(path)
            if len(pending) == 20:
                break
        for path in pending:
            try:
                run_one(config, key, path)
            except Exception:
                # Do not print signed requests, account IDs, credentials or raw errors.
                if re.fullmatch(r'[a-f0-9]{64}\.request\.json', path.name):
                    token = path.name.split('.')[0]
                    queue.atomic(path.with_name(token + '.status.json'),
                        queue.encode(key, {'id': token, 'state': 'needs_review'}))
        publish_bindings(config)


if __name__ == '__main__':
    main()
