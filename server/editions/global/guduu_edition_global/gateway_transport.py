# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded direct HTTPS JSON transport for the configured platform gateway."""
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
from .model import endpoint_parts, ModelUnavailable


def parse_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ModelUnavailable()
            result[key] = value
        return result
    def reject(value): raise ModelUnavailable()
    if len(raw) > 65536: raise ModelUnavailable()
    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=reject)


class GatewayTransport:
    def post(self, url, data):
        return self._post(url, data, False)[0]

    def post_with_usage(self, url, data):
        return self._post(url, data, True)

    def _post(self, url, data, usage_requested):
        raw = secured = connection = timer = None
        deadline = time.monotonic() + 30
        def remaining(cap=10):
            value = deadline - time.monotonic()
            if value <= 0: raise ModelUnavailable()
            return min(cap, value)
        try:
            target = endpoint_parts(url)
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            if len(body) > 65536: raise ModelUnavailable()
            host, port = target.hostname, target.port or 443
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            if not addresses: raise ModelUnavailable()
            for family, kind, proto, _, address in addresses:
                ip = ipaddress.ip_address(address[0])
                if (family not in (socket.AF_INET, socket.AF_INET6) or not ip.is_global or ip.is_multicast or
                    isinstance(ip, ipaddress.IPv6Address) and (ip.sixtofour or ip.teredo)):
                    raise ModelUnavailable()
            remaining()
            family, kind, proto, _, address = addresses[0]
            raw = socket.socket(family, kind, proto)
            raw.settimeout(remaining()); raw.connect(address); raw.settimeout(remaining())
            secured = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            secured.settimeout(remaining())
            def interrupt():
                try: secured.shutdown(socket.SHUT_RDWR)
                except OSError: pass
            timer = threading.Timer(max(0, deadline-time.monotonic()), interrupt)
            timer.daemon = True; timer.start()
            connection = http.client.HTTPSConnection(host, port, timeout=remaining())
            connection.auto_open = 0
            connection.sock = secured
            connection.request('POST', target.path, body=body, headers={'Content-Type':'application/json',
                'Accept':'application/json', 'Accept-Encoding':'identity', 'Connection':'close',
                **({'X-GuDuu-AI-Usage':'1'} if usage_requested else {})})
            secured.settimeout(remaining(30))
            response = connection.getresponse()
            if (response.status != 200 or response.getheader('Content-Type','').split(';')[0].strip().lower() != 'application/json' or
                response.getheader('Content-Encoding','identity').strip().lower() != 'identity'):
                raise ModelUnavailable()
            length = response.getheader('Content-Length')
            if length is not None and (not length.isascii() or not length.isdigit() or int(length) > 65536):
                raise ModelUnavailable()
            parts, size = [], 0
            while not response.isclosed():
                secured.settimeout(remaining(30))
                part = response.read1(min(4096,65537-size))
                if not part: break
                parts.append(part); size += len(part)
                if size > 65536: raise ModelUnavailable()
            remaining()
            if length is not None and size != int(length): raise ModelUnavailable()
            usage = None
            if usage_requested:
                try:
                    from .reported_usage import normalize
                    raw_usage = response.getheader('X-GuDuu-AI-Usage-V1', 'null')
                    usage = normalize(parse_json(raw_usage.encode())) if len(raw_usage) <= 256 else None
                except Exception:
                    usage = None
            return parse_json(b''.join(parts)), usage
        except Exception:
            raise ModelUnavailable() from None
        finally:
            if timer is not None:
                timer.cancel(); timer.join()
            if connection is not None: connection.close()
            if secured is not None: secured.close()
            if raw is not None: raw.close()
