# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit service process; no work starts merely by loading the web app."""
import os
import signal
import threading
import logging

def main():
    from guduu_node_identity.serve import build_app,load_config,CONFIG_ENV
    app=build_app(load_config(os.environ[CONFIG_ENV]))
    service=app.extensions.get('guduu_channel_ai')
    if not service or not service.agent:raise SystemExit('Personal task agent schema/configuration unavailable')
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    while not stop.is_set():
        try:service.agent.tick()
        except Exception:logging.getLogger(__name__).warning('Task worker tick unavailable')
        stop.wait(2)
if __name__=='__main__':main()
