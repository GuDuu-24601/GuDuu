#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Launch Synapse and restart it when its configuration changes.

Federation is changed from the command line or the setup page, by rewriting
homeserver.yaml. Synapse only reads that file on start, so this launcher runs the
image's own start script as a child, and exits once the file's content changes;
Docker's restart policy then starts Synapse with the new settings. Nothing outside
this container needs the right to restart it.
"""
import hashlib
import os
import signal
import subprocess
import sys
import time

CONFIG = os.environ.get('SYNAPSE_CONFIG_PATH', '/state/homeserver.yaml')
START = os.environ.get('GUDUU_SYNAPSE_START', '/start.py')


def digest(path=None):
    with open(path or CONFIG, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def run(interval=2.0, popen=subprocess.Popen, sleep=time.sleep):
    seen = digest()
    child = popen([START])
    forward = lambda number, frame: child.send_signal(number)
    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    while child.poll() is None:
        sleep(interval)
        try:
            changed = digest() != seen
        except OSError:
            continue
        if changed:
            child.terminate()
            try:
                child.wait(60)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            return 0
    return child.poll()


if __name__ == '__main__':
    sys.exit(run())
