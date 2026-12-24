# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Drain one Matrix sync batch before exiting the listener process."""
import signal
import time


def serve(initialize, identities, poll):
    stopping = False

    def request_stop(signum, frame):
        # A Python signal callback can interrupt SQLite or a lock holder.
        nonlocal stopping
        stopping = True

    handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        initialize()
        while not stopping:
            for item in identities():
                if stopping:
                    return
                try:
                    # Only poll owns the sync cursor. Never advance it on shutdown.
                    poll(item['owner'])
                except Exception:
                    if stopping:
                        raise SystemExit('Channel poll interrupted before drain confirmation') from None
                    continue
            deadline = time.monotonic() + 3
            while not stopping:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.1, remaining))
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
