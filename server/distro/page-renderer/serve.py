# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One socket-activated request: render one page, or pass one step to a browser session."""
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

from wire import SCHEMA, SESSION_SCHEMA, STATES, address, read, write

CONFIG = Path('/etc/guduu-page-renderer.json')
TIMEOUT = 40
LABEL = 'guduu-browser-session'
LIFE = 22 * 60
STEPS = {'open': {'url'}, 'act': {'action', 'element', 'text'}, 'submit': {'element'}, 'send': {'digest'}, 'close': set(),
         'view': {'after'}, 'owner': {'action', 'x', 'y', 'text'}, 'resume': set()}


def command(config, name, session=False):
    if (not re.fullmatch(r'sha256:[a-f0-9]{64}', config['image']) or config.get('runtime') != 'runsc'
            or not re.fullmatch(r'[a-z0-9-]{1,60}', config['network']) or config['network'] in ('host', 'bridge', 'none')
            or not re.fullmatch(r'http://[0-9.]+:8767', config['proxy'])):
        raise ValueError('RENDERER_CONFIGURATION_INVALID')
    kind = ['-d', '--label', f'{LABEL}={int(time.time()) + LIFE}', '--entrypoint', 'python3'] if session else ['-i']
    return ['docker', 'run', '--rm', *kind, '--name', name, '--pull=never', '--runtime=runsc', '--network', config['network'],
            '--dns', '127.0.0.1', '--read-only', '--user', '1000:1000', '--cap-drop=ALL', '--security-opt=no-new-privileges',
            '--cpus=1', '--memory=1g', '--memory-swap=1g', '--pids-limit=256', '--ulimit', 'core=0', '--ipc=none',
            '--log-driver=none', '--tmpfs', '/tmp:rw,nosuid,nodev,size=268435456,uid=1000,gid=1000,mode=0700',
            '--env', 'HOME=/tmp', '--env', 'RENDER_PROXY=' + config['proxy'], config['image'], *(['/app/session.py'] if session else [])]


def quiet(run, args):
    return run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)


def running(run):
    """Names of live sessions, after removing any that outlived its own limit."""
    listed = run(['docker', 'ps', '--filter', 'label=' + LABEL, '--format', '{{.Names}} {{.Label "' + LABEL + '"}}'],
                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True).stdout.decode().split('\n')
    live = []
    for name, end in (line.split(' ', 1) for line in listed if ' ' in line):
        if time.time() > int(end):
            quiet(run, ['docker', 'kill', name])
        else:
            live.append(name)
    return live


def session_step(stream, request, config, run):
    """Every step names one unguessable session; the container holds no account and no owner."""
    op = request.get('op')
    if (op not in STEPS or set(request) != {'schema', 'op', 'session'} | STEPS[op]
            or any(type(v) is not str for v in request.values()) or not re.fullmatch('[a-f0-9]{32}', request['session'])):
        raise ValueError('INVALID_REQUEST')
    name = 'guduu-browser-' + request['session']
    state = {'send': 'sent_unknown', 'open': 'page_unavailable', 'view': 'no_picture'}.get(op, 'session_ended')
    try:
        if op == 'close':
            quiet(run, ['docker', 'kill', name])
            return write(stream, {'schema': SESSION_SCHEMA, 'state': 'closed'})
        live = running(run)
        if op == 'open':
            address(request['url'])
            if len(live) >= config.get('sessions', 2):
                return write(stream, {'schema': SESSION_SCHEMA, 'state': 'busy'})
            run(command(config, name, session=True), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=True)
        elif name not in live:
            # Nothing can have been sent by a browser that no longer exists.
            return write(stream, {'schema': SESSION_SCHEMA, 'state': 'session_ended'})
        frame = io.BytesIO()
        write(frame, {k: v for k, v in request.items() if k not in ('schema', 'session')})
        done = run(['docker', 'exec', '-i', name, 'python3', '/app/step.py'], input=frame.getvalue(), stdout=subprocess.PIPE,
                   stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=True)
        result = read(io.BytesIO(done.stdout))
        if result.get('schema') != SESSION_SCHEMA or type(result.get('state')) is not str:
            raise ValueError('INVALID_RESULT')
    except (OSError, ValueError, subprocess.SubprocessError):
        try:
            if op != 'view':  # A missing picture is no reason to end the work.
                quiet(run, ['docker', 'kill', name])
        except (OSError, subprocess.SubprocessError):
            pass
        result = {'schema': SESSION_SCHEMA, 'state': state}
    write(stream, result)


def handle(stream, config, run=subprocess.run):
    request = read(stream)
    if request.get('schema') == SESSION_SCHEMA:
        return session_step(stream, request, config, run)
    if set(request) != {'schema', 'url'} or request['schema'] != SCHEMA:
        raise ValueError('INVALID_REQUEST')
    address(request['url'])
    name = 'guduu-page-render-' + uuid.uuid4().hex
    frame = io.BytesIO()
    write(frame, request)
    try:
        done = run(command(config, name), input=frame.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                   timeout=TIMEOUT, check=True)
        result = read(io.BytesIO(done.stdout))
        if result.get('schema') != SCHEMA or result.get('url') != request['url'] or result.get('state') not in STATES:
            raise ValueError('INVALID_RESULT')
    except (OSError, ValueError, subprocess.SubprocessError):
        # Killing the client does not stop the container.
        run(['docker', 'kill', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        result = {'schema': SCHEMA, 'url': request['url'], 'state': 'page_unavailable'}
    write(stream, result)


if __name__ == '__main__':
    settings = json.loads(CONFIG.read_text())
    with socket.socket(fileno=os.dup(0)) as connection:
        connection.settimeout(60)
        if struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != settings['caller_uid']:
            sys.exit(1)
        with connection.makefile('rwb') as pipe:
            handle(pipe, settings)
