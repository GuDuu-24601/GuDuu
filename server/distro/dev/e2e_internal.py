#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run existing browser-style acceptance entirely inside the isolated network.

Dev OIDC redirect origins intentionally use localhost. Local TCP forwarders preserve
those origins without publishing ports or granting the test client internet access.
Run in the Identity image on the compose internal network; see standalone docs.
"""
import runpy
import select
import socket
import socketserver
import threading
from pathlib import Path

class Forwarder(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.create_connection(self.server.destination, timeout=20) as upstream:
            peers=[self.request,upstream]
            while True:
                ready,_,_=select.select(peers,[],[],30)
                if not ready:return
                for source in ready:
                    data=source.recv(65536)
                    if not data:return
                    (upstream if source is self.request else self.request).sendall(data)

class Listener(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True

listeners=[]
try:
    for service,port in (('identity',8090),('mas',8080),('synapse',8008)):
        server=Listener(('127.0.0.1',port),Forwarder)
        server.destination=(service,port)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        listeners.append(server)
    runpy.run_path(str(Path(__file__).with_name('e2e_login.py')),run_name='__main__')
finally:
    for server in listeners:server.shutdown();server.server_close()
