# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded, non-streaming Chat Completions adapter. No tools or retries."""
import http.client
import ipaddress
import json
import socket
import ssl
import time
from urllib.parse import urlsplit
from guduu_editions.interfaces import TurnResult


class ModelUnavailable(Exception):
    def __init__(self):
        super().__init__('Model request unavailable')


def endpoint_parts(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or any(c.isspace() for c in endpoint):
        raise ValueError('Invalid model endpoint')
    url = urlsplit(endpoint)
    if url.scheme != 'https' or not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
        raise ValueError('Model endpoint requires HTTPS without credentials or query')
    _ = url.port  # Accessing .port validates it: an invalid port raises ValueError here.
    return url


class ModelFactory:
    def __init__(self, endpoints):
        if type(endpoints) is not list or not 1 <= len(endpoints) <= 20:
            raise ValueError('Provide 1 to 20 model endpoints')
        for endpoint in endpoints:
            endpoint_parts(endpoint)
        self.endpoints = frozenset(endpoints)

    def supports(self, endpoint):
        return endpoint in self.endpoints

    def __call__(self, endpoint, model, key, *, deadline=30, max_output_tokens=2048):
        if not self.supports(endpoint):
            raise ModelUnavailable()
        return ChatModel(endpoint, model, key, deadline=deadline, max_output_tokens=max_output_tokens)


class ChatModel:
    provider_id = 'chat-completions'

    def __init__(self, endpoint, model, key, *, deadline=30, max_output_tokens=2048):
        # Both limits are chosen by the trusted host, never by a browser or a model.
        if (type(deadline) is not int or not 10 <= deadline <= 300
                or type(max_output_tokens) is not int or not 256 <= max_output_tokens <= 16384):
            raise ValueError('Invalid model limits')
        self.reported_usage = None
        self.url = endpoint_parts(endpoint)
        self.model, self._key = model, key
        self._deadline, self._max_output_tokens = deadline, max_output_tokens

    def complete_with_tools(self, messages, tools):
        self.reported_usage = None
        connection = None
        try:
            if tools or any(m.role not in {'system', 'user'} or m.tool_calls for m in messages):
                raise ModelUnavailable()
            body = json.dumps(dict(model=self.model, messages=[dict(role=m.role, content=m.content) for m in messages],
                stream=False, max_completion_tokens=self._max_output_tokens, response_format={'type':'json_object'})).encode()
            if len(body) > 65536 or not self._key or any(ord(c) < 33 or ord(c) > 126 for c in self._key):
                raise ModelUnavailable()
            host, port = self.url.hostname, self.url.port or 443
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
                raise ModelUnavailable()
            family, kind, proto, _, address = addresses[0]
            deadline = time.monotonic() + self._deadline
            raw = socket.socket(family, kind, proto)
            try:
                raw.settimeout(10)
                raw.connect(address)
                secured = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            except BaseException:
                raw.close()
                raise
            connection = http.client.HTTPSConnection(host, port, timeout=10)
            connection.sock = secured
            # A preconnected TLS socket pins the validated IP; HTTP never resolves the name again.
            connection.request('POST', self.url.path.rstrip('/') + '/chat/completions', body=body,
                headers={'Authorization':'Bearer '+self._key, 'Content-Type':'application/json', 'Accept':'application/json'})
            # A non-streaming completion sends nothing until it is finished, so the wait
            # for the first byte is bounded by the whole remaining budget, not by 10 seconds.
            secured.settimeout(max(1, deadline - time.monotonic()))
            response = connection.getresponse()
            if response.status != 200 or response.getheader('Content-Type','').split(';')[0] != 'application/json':
                raise ModelUnavailable()
            chunks, size = [], 0
            while not response.isclosed():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ModelUnavailable()
                secured.settimeout(min(10, remaining))
                part = response.read1(min(4096, 65537-size))
                if not part: break
                chunks.append(part); size += len(part)
                if size > 65536: raise ModelUnavailable()
            result = json.loads(b''.join(chunks))
            usage=result.get('usage')
            if type(usage) is dict and all(type(usage.get(k)) is int and 0 <= usage[k] <= 10**12 for k in ('prompt_tokens','completion_tokens','total_tokens')) and usage['prompt_tokens']+usage['completion_tokens']==usage['total_tokens']:
                self.reported_usage=dict(input_tokens=usage['prompt_tokens'],output_tokens=usage['completion_tokens'],total_tokens=usage['total_tokens'])
            choices = result['choices']
            if type(choices) is not list or len(choices) != 1 or choices[0]['finish_reason'] != 'stop':
                raise ModelUnavailable()
            message = choices[0]['message']
            if message.get('tool_calls') or message.get('function_call') or message.get('refusal') or not isinstance(message.get('content'), str) or not message['content'].strip():
                raise ModelUnavailable()
            return TurnResult(text=message['content'])
        except Exception:
            raise ModelUnavailable() from None
        finally:
            self._key = ''
            if connection is not None:
                connection.close()
