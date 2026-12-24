# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""HTTPX facade: protect the final request after hooks, including redirects/streams.

No global monkey patch. Only the audited local gateway transport imports raw httpx.
Unknown paths fail closed when required privacy is configured.
"""
from contextlib import contextmanager
import httpx as _httpx
from guduu_personal.privacy import privacy_boundary

class Client(_httpx.Client):
    def _send_single_request(self,request):
        from guduu_personal.connectors import read_diagnostics
        trace = read_diagnostics.current()
        if trace is None:
            return super()._send_single_request(privacy_boundary.protect(request))
        trace.check()
        request = privacy_boundary.protect(request)
        trace.request(request)
        try:
            response = super()._send_single_request(request)
        except _httpx.HTTPError as exc:
            trace.error = ('connect_timeout' if isinstance(exc, _httpx.ConnectTimeout) else
                           'read_timeout' if isinstance(exc, _httpx.ReadTimeout) else 'network')
            raise
        trace.response(response)
        trace.check()
        return response

class AsyncClient(_httpx.AsyncClient):
    async def _send_single_request(self,request):
        return await super()._send_single_request(await privacy_boundary.protect_async(request))

def request(method,url,**kwargs):
    with Client() as client:return client.request(method,url,**kwargs)

def get(url,**kwargs):return request('GET',url,**kwargs)
def post(url,**kwargs):return request('POST',url,**kwargs)
def put(url,**kwargs):return request('PUT',url,**kwargs)
def patch(url,**kwargs):return request('PATCH',url,**kwargs)
@contextmanager
def stream(method,url,**kwargs):
    with Client() as client:
        with client.stream(method,url,**kwargs) as response:yield response
def _request_without_body(method, url, **kwargs):
    client_options = {key: kwargs.pop(key) for key in ('verify', 'proxy', 'trust_env') if key in kwargs}
    with Client(**client_options) as client:
        return getattr(client, method)(url, **kwargs)

def head(url, **kwargs):
    return _request_without_body('head', url, **kwargs)

def options(url, **kwargs):
    return _request_without_body('options', url, **kwargs)

def delete(url, **kwargs):
    return _request_without_body('delete', url, **kwargs)

# Keep compatibility with connector transports, value types and exceptions.
# New HTTP helpers must opt into the guarded clients above.
from httpx import (
    ByteStream, HTTPError, HTTPStatusError, HTTPTransport, MockTransport,
    ReadTimeout, Request, Response, Timeout, TimeoutException,
)
