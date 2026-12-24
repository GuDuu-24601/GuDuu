# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""API host: pass one page-renderer frame over a pinned SSH key to the execution host.

Runs per connection in place of serve.py, so the node uses the same local socket. The key
can only start relay.py there. On any doubt the connection closes without an answer, which
the node already treats as an unknown result; nothing is ever repeated here.
"""
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path

from wire import SCHEMA, SESSION_SCHEMA, read, write

CONFIG = Path('/etc/guduu-page-renderer-link.json')


def command(config, key):
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,30}@[0-9a-f.:]+', config['target']) or not Path(config['known_hosts']).is_absolute():
        raise ValueError('LINK_CONFIGURATION_INVALID')
    options = {'BatchMode': 'yes', 'StrictHostKeyChecking': 'yes', 'UserKnownHostsFile': config['known_hosts'], 'GlobalKnownHostsFile': '/dev/null',
               'IdentitiesOnly': 'yes', 'IdentityFile': key, 'PreferredAuthentications': 'publickey', 'ClearAllForwardings': 'yes',
               'ConnectTimeout': '8', 'ServerAliveInterval': '10', 'ServerAliveCountMax': '3'}
    return ['ssh', '-T', '-F', '/dev/null', *(part for name, value in options.items() for part in ('-o', f'{name}={value}')), config['target']]


def handle(stream, config, key, run=subprocess.run):
    request = read(stream)
    if request.get('schema') not in (SCHEMA, SESSION_SCHEMA):
        raise ValueError('INVALID_REQUEST')
    frame = io.BytesIO()
    write(frame, request)
    done = run(command(config, key), input=frame.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=65, check=True)
    result = read(io.BytesIO(done.stdout))
    if result.get('schema') != request['schema']:
        raise ValueError('INVALID_RESULT')
    write(stream, result)


if __name__ == '__main__':
    settings = json.loads(CONFIG.read_text())
    with socket.socket(fileno=os.dup(0)) as connection:
        connection.settimeout(70)
        if struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != settings['caller_uid']:
            sys.exit(1)
        with connection.makefile('rwb') as pipe:
            handle(pipe, settings, os.environ['CREDENTIALS_DIRECTORY'] + '/key')
