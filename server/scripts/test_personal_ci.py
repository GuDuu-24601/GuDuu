#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run personal-server fixture modules in credential-free, isolated processes."""
from personal_test_layout import fixtures, fixture_import_paths
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'editions/global/personal'
FENCE = '''import socket
def deny(*args, **kwargs):
    raise RuntimeError('CI_NETWORK_DISABLED')
socket.socket.connect = deny
socket.socket.connect_ex = deny
socket.create_connection = deny
socket.getaddrinfo = deny
'''


LOOPBACK_FENCE = "import socket\n_connect, _connect_ex, _resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo\ndef local(address):\n    if not isinstance(address, tuple) or address[0] not in ('127.0.0.1', '::1'):\n        raise RuntimeError('CI_NETWORK_DISABLED')\ndef connect(self, address):\n    local(address)\n    return _connect(self, address)\ndef connect_ex(self, address):\n    local(address)\n    return _connect_ex(self, address)\ndef resolve(host, port, *args, **kwargs):\n    if host == 'localhost':\n        host = '127.0.0.1'\n    local((host, port))\n    return _resolve(host, port, *args, **kwargs)\nsocket.socket.connect = connect\nsocket.socket.connect_ex = connect_ex\nsocket.getaddrinfo = resolve\n"

def run_module(path, output, *, allow_loopback=False, executables=()):
    with tempfile.TemporaryDirectory(prefix='guduu-ci-') as folder:
        sandbox = Path(folder)
        (sandbox / 'sitecustomize.py').write_text(LOOPBACK_FENCE if allow_loopback else FENCE)
        binary_dir = sandbox / 'bin'
        binary_dir.mkdir()
        for name in executables:
            resolved = shutil.which(name)
            if not resolved:
                raise RuntimeError('Required fixture executable missing: ' + name)
            (binary_dir / name).symlink_to(resolved)
        paths = [sandbox, MODULE, *fixture_import_paths(MODULE), ROOT / 'editions/global', ROOT / 'contracts',
                 *sorted((ROOT / 'packages').iterdir()),
                 *sorted((ROOT / 'node').iterdir())]
        env = {'PATH': str(binary_dir) + os.pathsep + os.defpath, 'HOME': folder, 'TMPDIR': folder,
               'PYTHONPATH': os.pathsep.join(map(str, paths)),
               'PERSONAL_AI_DATA': str(sandbox / 'data'), 'PERSONAL_NODE_MODE': 'managed',
               'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
        xml = output / (path.stem + '.xml')
        code = """import socket,sys,pytest
try: socket.create_connection(('fixture.invalid',443))
except RuntimeError as exc: assert str(exc)=='CI_NETWORK_DISABLED'
else: raise AssertionError('network fence missing')
raise SystemExit(pytest.main(sys.argv[1:]))
"""
        try:
            result = subprocess.run(
                [sys.executable, '-c', code, '-q', '--junitxml=' + str(xml), str(path)],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
            (output / (path.stem + '.log')).write_text(result.stdout + result.stderr)
            counts = dict(tests=0, failures=0, errors=0, skipped=0)
            if xml.exists():
                for suite in ET.parse(xml).getroot().iter('testsuite'):
                    for key in counts:
                        counts[key] += int(suite.get(key, '0'))
            passed = result.returncode == 0 and counts['tests'] > counts['skipped']
            row = {'module': path.name, 'exit_code': result.returncode, **counts,
                   'status': 'passed' if passed else 'failed'}
        except subprocess.TimeoutExpired:
            row = {'module': path.name, 'status': 'timeout'}
        print(row['status'], path.name, flush=True)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--module', action='append', help='Run a named test module (repeatable).')
    parser.add_argument('--jobs', type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    report = args.report.resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    report.unlink(missing_ok=True)
    modules = sorted(fixtures(MODULE).values())
    assert len({path.stem for path in modules}) == len(modules), 'Ambiguous report filename'
    image_modules = {'test_converter_isolation_candidate.py'}
    if not args.module:
        modules = [path for path in modules if path.name not in image_modules]
    if args.module:
        known = {path.name for path in modules}
        if set(args.module) - known:
            parser.error('Unknown test module')
        modules = [path for path in modules if path.name in args.module]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(lambda path: run_module(path, report.parent), modules))
    passed = bool(rows) and all(row['status'] == 'passed' for row in rows)
    report.write_text(json.dumps({'status': 'passed' if passed else 'failed',
        'isolation': 'per-module temporary HOME/data; no inherited credentials; Python sockets denied',
        'live_acceptance': False,
        'separate_required_gate': 'scripts/check_privacy_runtime.py --image (Linux kernel isolation)',
        'image_only_modules': sorted(image_modules), 'modules': rows}, indent=2) + '\n')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
