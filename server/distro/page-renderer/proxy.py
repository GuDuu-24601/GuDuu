# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The only way out of a render container: HTTPS tunnels to public addresses.

Names are resolved here and the checked address is the one connected to, so a name
cannot point at a private host between the check and the connection. Nothing is logged
about destinations. Operator networks listed in `deny` stay unreachable even when they
have public addresses.
"""
import http.server
import ipaddress
import json
import select
import socket
import sys
import threading
import time
from pathlib import Path

from wire import public_ip

SECONDS, BYTES = 40, 40 * 1024 * 1024


def resolve(host, deny=()):
    """A checked (family, sockaddr) for this name, or ValueError."""
    name = host.strip('[]').lower().rstrip('.')
    try:
        name = str(ipaddress.ip_address(name))
    except ValueError:
        if '.' not in name or name.endswith(('.localhost', '.local', '.internal')):
            raise ValueError('DESTINATION') from None
        name += '.'  # Never complete a name with a local search domain.
    rows = socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
    if not rows:
        raise ValueError('DESTINATION')
    for row in rows:
        ip = ipaddress.ip_address(row[4][0])
        if not public_ip(ip) or any(ip in network for network in deny if network.version == ip.version):
            raise ValueError('DESTINATION')
    return rows[0][0], rows[0][4]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        upstream = None
        try:
            host, port = self.path.rsplit(':', 1)
            if port != '443':
                raise ValueError('DESTINATION')
            family, endpoint = resolve(host, self.server.deny)
            upstream = socket.socket(family, socket.SOCK_STREAM)
            upstream.settimeout(8)
            upstream.connect(endpoint)
        except (OSError, ValueError):
            if upstream:
                upstream.close()
            self.send_error(403)
            return
        try:
            self.send_response(200)
            self.end_headers()
            end, total = time.monotonic() + SECONDS, 0
            while time.monotonic() < end and total < BYTES:
                ready, _, _ = select.select([self.connection, upstream], [], [], 5)
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    total += len(data)
                    (upstream if source is self.connection else self.connection).sendall(data)
        except OSError:
            pass
        finally:
            upstream.close()
            self.close_connection = True


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, bind, deny=(), limit=96):
        self.deny = [ipaddress.ip_network(v) for v in deny]
        self.slots = threading.BoundedSemaphore(limit)
        super().__init__(bind, Handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(15)
        return connection, address

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


if __name__ == '__main__':
    config = json.loads(Path(sys.argv[1]).read_text())
    if type(config.get('deny')) is not list or not config['deny']:
        raise SystemExit('List the operator public networks in deny')
    Server((config['bind'], 8767), config['deny']).serve_forever()
