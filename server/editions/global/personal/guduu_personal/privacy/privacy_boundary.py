# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Required privacy at the final HTTP payload; no raw fallback or implicit approval."""
import http.client
import socket
import ssl
import base64
import re
import contextvars
from contextlib import contextmanager
import hashlib
import hmac
import json
from guduu_personal.privacy import privacy_mode
from guduu_personal.privacy import privacy_oauth
import os
import stat
import threading
import httpx as _httpx

_permit=contextvars.ContextVar('privacy_permit',default=None)

_routes=contextvars.ContextVar('privacy_platform_routes',default=None)
_scope=contextvars.ContextVar('privacy_scope',default=None)
_credential=contextvars.ContextVar('privacy_credential_authority',default=None)

@contextmanager
def credential_scope(authority):
    if authority is not None and (type(authority) is not str or len(authority)!=64 or any(c not in '0123456789abcdef' for c in authority)):raise RuntimeError('LOCAL_PRIVACY_AUTHORITY_INVALID')
    token=_credential.set(authority)
    try:yield
    finally:_credential.reset(token)

def permit_identity(request,body):
    model = json.loads(request.content)['model']
    return {**body, '_transport_authorization':hashlib.sha256(request.headers.get('authorization','').encode()).hexdigest(),
            '_transport_model': hashlib.sha256(model.encode()).hexdigest()}


def clear_scope():
    _routes.set(None)
    _scope.set(None)
    _credential.set(None)
    _permit.set(None)

def bind_actor(actor,node):
    if type(actor) is not str or not actor:raise RuntimeError('LOCAL_PRIVACY_SCOPE_REQUIRED')
    scope=hashlib.sha256((str(node)+'\0'+actor).encode()).hexdigest()
    if _scope.get()!=scope or _routes.get() is None:
        _routes.set({})
    _scope.set(scope)

def required():
    mode=privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY')
    if mode not in ('0','1'):raise RuntimeError('LOCAL_PRIVACY_CONFIGURATION_INVALID')
    return mode=='1'

def local_identity_request(request):
    # Node-private authentication precedes actor binding. Only the bearer may
    # traverse this route; never forward caller-selected headers or extensions.
    if os.environ.get('PERSONAL_AI_MATRIX', '').rstrip('/') != 'http://synapse:8008':
        return None
    if request.method != 'GET' or str(request.url) != 'http://synapse:8008/_matrix/client/v3/account/whoami':
        return None
    auth = request.headers.get('authorization', '')
    if not auth.startswith('Bearer ') or len(auth) > 8192 or request.content or set(request.extensions) - {'timeout'}:
        raise RuntimeError('LOCAL_PRIVACY_IDENTITY_UNAVAILABLE')
    return type(request)('GET', str(request.url), headers={'Authorization': auth},
                         extensions=request.extensions)


NUMBER_SERVICE = 'http://node-numbers-admin:8093'


def number_url():
    """The node's own number service. The address is fixed in code, never taken from configuration."""
    return NUMBER_SERVICE + '/people/number'


def local_number_request(request):
    # The person's own number and its history, read with their own bearer on this node.
    # Same rule as whoami: only the bearer crosses; no body, query or other headers.
    url = number_url()
    if request.method != 'GET' or str(request.url) != url:
        return None
    auth = request.headers.get('authorization', '')
    if not auth.startswith('Bearer ') or len(auth) > 8192 or request.content or set(request.extensions) - {'timeout'}:
        raise RuntimeError('LOCAL_PRIVACY_NUMBER_UNAVAILABLE')
    return type(request)('GET', url, headers={'Authorization': auth}, extensions=request.extensions)


def platform_metadata(config_path, settings, path, body):
    """Send only operator-authenticated catalog and bounded routing metadata."""
    from judgment_schema import TASK_TYPES
    from platform_endpoint import approved_endpoint

    config = json.loads(config_path.read_text())
    endpoint = config['endpoint']
    if not approved_endpoint(endpoint) or settings.get('endpoint') != endpoint:
        raise ValueError('INVALID_PLATFORM_PIN')
    token = settings['key']
    encoded, signature = token.split('.')
    expected = hmac.new(bytes.fromhex(config['secret']), encoded.encode('ascii'), hashlib.sha256)
    if not hmac.compare_digest(expected.hexdigest(), signature):
        raise ValueError('INVALID_PLATFORM_AUTHORITY')

    catalog = path == '/models' and body is None
    if not catalog:
        enums = {'mode': ('auto', 'manual'), 'complexity': ('standard', 'complex'),
                 'task_type': TASK_TYPES, 'difficulty': ('standard', 'complex', 'expert'),
                 'search_profile': ('terminal_research', 'private_dialogue'),
                 'generation_profile': ('private_dialogue', 'channel_dialogue')}
        required_fields = {'mode', 'model_id', 'complexity', 'task_type', 'difficulty', 'allowed_pools'}
        if (path != '/resolve' or type(body) is not dict or not required_fields <= body.keys()
                or body.keys() - (required_fields | {'eligible_ids', 'search_profile', 'generation_profile'})):
            raise ValueError('INVALID_PLATFORM_ROUTE')
        if any(type(body[k]) is not str or body[k] not in values for k, values in enums.items() if k in body):
            raise ValueError('INVALID_PLATFORM_ROUTE')
        pools = body['allowed_pools']
        ids = body.get('eligible_ids', [])
        if (type(pools) is not list or len(pools) > 3 or any(p not in ('general','opus','fable') for p in pools)
                or type(body['model_id']) is not str or type(ids) is not list or len(ids) > 512
                or any(type(v) is not str or not v for v in ids)):
            raise ValueError('INVALID_PLATFORM_ROUTE')

    with _httpx.Client(timeout=8, trust_env=False, follow_redirects=False,
                       headers={'Authorization':'Bearer ' + token}) as client:
        def read(method, suffix, **kwargs):
            with client.stream(method, endpoint + suffix, **kwargs) as response:
                if response.status_code != 200:
                    raise ValueError('PLATFORM_UNAVAILABLE')
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > 50000:
                        raise ValueError('PLATFORM_UNAVAILABLE')
                    raw.extend(chunk)
                return json.loads(raw)

        if catalog:
            return read('GET', '/models')
        requested = set(ids)
        if body['model_id']:
            requested.add(body['model_id'])
        if requested:
            rows = read('GET', '/models')['models']
            if not requested <= {row['id'] for row in rows}:
                raise ValueError('INVALID_PLATFORM_MODEL')
        client.cookies.clear()
        route = read('POST', '/resolve', json=body)
        ticket = route.get('model')
        if isinstance(ticket, str) and ticket.startswith('guduu-route.'):
            remember_platform_route(route, config, encoded, endpoint)
        return route


def remember_platform_route(route, config, caller, endpoint):
    # Trust only the exact /resolve response from the authenticated operator path.
    def decode(value):
        return json.loads(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4)))

    ticket = route['model']
    prefix, encoded, signature = ticket.split('.')
    claims = decode(encoded)
    identity = decode(caller)
    actual = route['actual_model']
    routes = _routes.get()
    if (prefix != 'guduu-route' or not re.fullmatch('[0-9a-f]{64}', signature)
            or not isinstance(actual, str) or not re.fullmatch('[a-zA-Z0-9._/:-]{1,128}', actual)
            or claims['actor'] != identity['actor'] or claims['id'] != identity['id']
            or claims['model_id'] != route['model_id'] or claims['revision'] != route['revision']
            or routes is None or len(routes) >= 256):
        raise ValueError('INVALID_PLATFORM_ROUTE')
    semantic = dict(claims)
    del semantic['id']
    digest = hashlib.sha256(json.dumps([config, semantic, actual], sort_keys=True,
                                       separators=(',', ':')).encode()).hexdigest()
    routes[ticket] = (endpoint + '/chat/completions', actual, digest)


def platform_route(url, model):
    if not isinstance(model, str) or not model.startswith('guduu-route.'):
        return None
    route = (_routes.get() or {}).get(model)
    if route is None or str(url) != route[0]:
        raise RuntimeError('LOCAL_PRIVACY_ROUTE_CHANGED')
    return route


def require_provider_admission():
    if required() and not privacy_mode.bridge_file():
        raise RuntimeError('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE')

def _token():
    path=privacy_mode.bridge_file()
    if not path:raise RuntimeError('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE')
    try:fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    except OSError:raise RuntimeError('LOCAL_PRIVACY_CONFIGURATION_INVALID') from None
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or not 32<=info.st_size<=256:raise ValueError()
        value=os.read(fd,257).decode().strip()
        if not 32<=len(value)<=256 or not all(c.isascii() and (c.isalnum() or c in '-_') for c in value):raise ValueError()
        return value
    except Exception:raise RuntimeError('LOCAL_PRIVACY_CONFIGURATION_INVALID') from None
    finally:os.close(fd)

def require_text_payload(payload):
    """Reject unreviewable media before routing, reservation or gateway transport.

    Never strip a media part and silently continue with a different task.
    Local extracted text remains eligible for the ordinary full-payload review.
    """
    if not required():return
    if type(payload) is not dict or type(payload.get('messages')) is not list:
        raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
    if any(k in payload for k in ('images','audio','video','files','attachments','modalities')):
        raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNSUPPORTED')
    if set(payload)-{'model','messages','max_tokens','temperature','top_p','stream'}:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
    if payload.get('stream',False) is not False:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
    from guduu_personal.privacy import privacy_media_transport
    payload=privacy_media_transport.references(payload)
    if 'model' in payload:
        from guduu_personal.privacy import privacy_av_transport
        if any(p['format']=='wav' for p in privacy_av_transport.parts(payload)) and not privacy_av_transport.audio_model(payload['model']):raise RuntimeError('LOCAL_PRIVACY_AUDIO_MODEL_UNSUPPORTED')
    for message in payload['messages']:
        if type(message) is not dict:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
        if any(k in message for k in ('images','image','audio','video','file','attachments')):
            raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNSUPPORTED')
        if set(message)!={'role','content'} or message['role'] not in ('system','user','assistant'):raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
        content=message.get('content')
        if type(content) is str:continue
        if type(content) is list and all(type(p) is dict and ((set(p)=={'type','text'} and p['type']=='text' and type(p['text']) is str) or p.get('type') in ('privacy_image','privacy_av')) for p in content):continue
        raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNSUPPORTED')
    return payload

def deny_media_egress():
    if required():raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNSUPPORTED')


def envelope(request):
    require_provider_admission()
    if not _scope.get():raise RuntimeError('LOCAL_PRIVACY_SCOPE_REQUIRED')
    if request.method!='POST' or request.url.scheme!='https' or request.url.query or request.url.fragment or request.url.username or request.url.password or request.url.port not in (None,443) or not request.url.path.endswith('/chat/completions'):
        raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
    if set(request.extensions) - {'timeout'}:
        raise RuntimeError('LOCAL_PRIVACY_TRANSPORT_UNSUPPORTED')
    allowed={'authorization','content-type','accept','user-agent','host','content-length','connection','accept-encoding',
             'x-stainless-lang','x-stainless-package-version','x-stainless-os','x-stainless-arch','x-stainless-runtime',
             'x-stainless-runtime-version','x-stainless-async','x-stainless-retry-count','x-stainless-read-timeout'}
    if set(request.headers)-allowed:raise RuntimeError('LOCAL_PRIVACY_HEADERS_UNSUPPORTED')
    if request.headers.get('content-type','').split(';')[0]!='application/json' or request.headers.get('content-encoding'):
        raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
    try:
        raw=request.content
        limit=6000000
        from guduu_personal.context import private_chat_context
        if private_chat_context._media.get():
            from attachment_protocol import MAX_MULTIMODAL_BYTES
            limit=MAX_MULTIMODAL_BYTES
        if len(raw)>limit:raise ValueError()
        def unique(pairs):
            value={}
            for key,item in pairs:
                if key in value:raise ValueError()
                value[key]=item
            return value
        payload=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
    except Exception:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED') from None
    route = platform_route(request.url, payload.get('model')) if type(payload) is dict else None
    if route is not None:
        payload = dict(payload, model=route[1])
    payload=require_text_payload(payload)
    if len(json.dumps(payload).encode())>512000:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
    from guduu_personal.billing import task_budget
    transport_scope=hashlib.sha256((_scope.get()+'\0'+('platform:'+_credential.get() if _credential.get() else request.headers.get('authorization',''))+'\0'+task_budget.task_id('unbound')).encode()).hexdigest()
    if route is not None:
        transport_scope = hashlib.sha256(('platform-route-v1'+'\0'+_scope.get()+'\0'+
                                         route[2]+'\0'+task_budget.task_id('unbound')).encode()).hexdigest()
    from guduu_personal.goals import goal_evidence_transport
    slot = goal_evidence_transport.authority(request.url, json.loads(raw))
    if slot:
        transport_scope = hashlib.sha256((transport_scope+'\0goal-evidence\0'+slot).encode()).hexdigest()
    from guduu_personal.goals import routines
    run = routines.authority(request.url, json.loads(raw))
    if run:
        transport_scope = hashlib.sha256((transport_scope+'\0routine-run\0'+run).encode()).hexdigest()
    return {'schema':'sovereign-egress-v1','scope':transport_scope,'target':str(request.url),'payload':payload}

def rewrite(request,response):
    if response.status_code!=200:
        if response.status_code==400:raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')
        if response.status_code==409:raise RuntimeError('LOCAL_PRIVACY_REVIEW_REQUIRED')
        raise RuntimeError('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE')
    try:
        if len(response.content)>600000:raise ValueError()
        value=response.json()
        if value['schema']!='sovereign-egress-v1' or value['cloud_sent'] is not False:raise ValueError()
        raw=json.dumps(value['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        if hashlib.sha256(raw).hexdigest()!=value['digest']:raise ValueError()
    except Exception:raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID') from None
    from guduu_personal.privacy import privacy_media_transport
    expected=envelope(request)['payload']
    if value['payload'].get('model') != expected['model']:
        raise RuntimeError('LOCAL_PRIVACY_ROUTE_CHANGED')
    restored=privacy_media_transport.materialize(value['payload'],expected)
    original=json.loads(request.content)['model']
    if isinstance(original,str) and original.startswith('guduu-route.'):
        restored['model']=original
    raw=json.dumps(restored,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    # Do not forward arbitrary metadata headers. Provider authorization is a
    # transport credential, never copied into the reviewed payload or gateway.
    headers={'content-type':'application/json','accept':'application/json'}
    if 'authorization' in request.headers:headers['authorization']=request.headers['authorization']
    # Preserve the SDK transport ABI: pinned OpenAI uses httpx2, our gateway uses httpx.
    return type(request)(request.method,str(request.url),headers=headers,content=raw,extensions=request.extensions)

def _ordinary(request):
    """A routine step of the user's own main-chat turn passes without gateway review."""
    from guduu_personal.privacy import ordinary_turn
    try:payload=json.loads(request.content)
    except ValueError:return False
    return ordinary_turn.covers(str(request.url),payload)

def protect(request):
    if not required():return request
    from guduu_personal.privacy import connector_review
    reviewed = connector_review.protect(request)
    if reviewed is not None:
        return reviewed
    from guduu_personal.goals import goal_matrix_transport
    local_goal = goal_matrix_transport.protected(request)
    if local_goal is not None:return local_goal
    from guduu_personal.channel import private_chat_transport
    local_chat = private_chat_transport.protected(request)
    if local_chat is not None:return local_chat
    from guduu_personal.privacy import privacy_memory_transport
    from guduu_personal.goals import goal_connector_privacy
    connector = goal_connector_privacy.protect(request)
    if connector is not None:return connector
    from guduu_personal.connectors import mcp_servers
    mcp = mcp_servers.protect(request)
    if mcp is not None:return mcp
    memory = privacy_memory_transport.protect(request)
    if memory is not None:return memory
    oauth = privacy_oauth.protected_request(request)
    if oauth is not None:
        return oauth
    identity = local_identity_request(request)
    if identity is not None:
        return identity
    number = local_number_request(request)
    if number is not None:
        return number
    from guduu_personal.discovery import external_feed
    public_feed = external_feed.protect(request)
    if public_feed is not None:
        return public_feed
    body=envelope(request)
    from guduu_personal.privacy import privacy_pairing; from guduu_personal.billing import task_budget
    if privacy_pairing.required():
        if not task_budget.has_context():raise RuntimeError('PRIVACY_DEVICE_REQUIRED')
        task_budget.ensure_dispatch()
    permit=_permit.get()
    if permit is not None:
        _permit.set(None)
        with permit.lock:
            if permit.used:raise RuntimeError('LOCAL_PRIVACY_REVIEW_SPENT')
            permit.used=True
        if permit.body!=permit_identity(request,body):raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
        return rewrite(request,permit.response)
    if _ordinary(request):return request
    try:
        with _httpx.Client(timeout=5,trust_env=False,follow_redirects=False) as gateway:
            response=gateway.post('http://127.0.0.1:18746/v3/egress/consume',json=body,headers={'Authorization':'Bearer '+_token()})
    except _httpx.HTTPError:raise RuntimeError('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE') from None
    return rewrite(request,response)

async def protect_async(request):
    if not required():return request
    identity = local_identity_request(request)
    if identity is not None:
        return identity
    number = local_number_request(request)
    if number is not None:
        return number
    body=envelope(request)
    from guduu_personal.privacy import privacy_pairing; from guduu_personal.billing import task_budget
    if privacy_pairing.required():
        if not task_budget.has_context():raise RuntimeError('PRIVACY_DEVICE_REQUIRED')
        task_budget.ensure_dispatch()
    permit=_permit.get()
    if permit is not None:
        _permit.set(None)
        with permit.lock:
            if permit.used:raise RuntimeError('LOCAL_PRIVACY_REVIEW_SPENT')
            permit.used=True
        if permit.body!=permit_identity(request,body):raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
        return rewrite(request,permit.response)
    if _ordinary(request):return request
    try:
        async with _httpx.AsyncClient(timeout=5,trust_env=False,follow_redirects=False) as gateway:
            response=await gateway.post('http://127.0.0.1:18746/v3/egress/consume',json=body,headers={'Authorization':'Bearer '+_token()})
    except _httpx.HTTPError:raise RuntimeError('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE') from None
    return rewrite(request,response)

class GuardedAsyncTransport(_httpx.AsyncBaseTransport):
    def __init__(self,transport):self.transport=transport
    async def handle_async_request(self,request):
        return await self.transport.handle_async_request(await protect_async(request))
    async def aclose(self):await self.transport.aclose()

def install_sdk_guard(client):
    # The SDK owns HTTPX internally; guard its final transport, after all hooks.
    if not hasattr(client,'_transport'):
        if required():raise RuntimeError('LOCAL_PRIVACY_TRANSPORT_UNSUPPORTED')
        return
    def wrap(transport):
        return transport if transport is None or isinstance(transport,GuardedAsyncTransport) else GuardedAsyncTransport(transport)
    client._transport=wrap(client._transport)
    client._mounts={pattern:wrap(transport) for pattern,transport in client._mounts.items()}

def deny_unreviewable():
    if required():raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')

def gateway(operation,body):
    if operation not in ('prepare','inspect','approve','consume','chat-preview','chat-send','connector-read'):raise RuntimeError('LOCAL_PRIVACY_OPERATION_UNSUPPORTED')
    try:
        with _httpx.Client(timeout=5,trust_env=False,follow_redirects=False) as client:
            response=client.post('http://127.0.0.1:18746/v3/egress/'+operation,json=body,headers={'Authorization':'Bearer '+_token()})
        if response.status_code!=200 or len(response.content)>600000:raise ValueError()
        value=response.json()
        if type(value) is not dict or value.get('schema')!='sovereign-egress-v1' or value.get('cloud_sent') is not False:raise ValueError()
        return value
    except (_httpx.HTTPError,ValueError):raise RuntimeError('LOCAL_PRIVACY_REVIEW_UNAVAILABLE') from None


def consume_for_dispatch(url,headers,payload):
    """Consume before marking a reservation dispatched; permit is task-local, one-shot."""
    request=_httpx.Request('POST',url,headers=headers,json=payload)
    body=envelope(request)
    safe=protect(request)
    from guduu_personal.privacy import privacy_media_transport
    safe_payload=privacy_media_transport.references(json.loads(safe.content))
    # The final transport compares the reviewed model, then restores the exact bound ticket.
    route = platform_route(safe.url, safe_payload.get('model'))
    if route is not None:
        safe_payload['model'] = route[1]
    safe_raw=json.dumps(safe_payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    response=_httpx.Response(200,json={'schema':'sovereign-egress-v1','cloud_sent':False,
        'payload':safe_payload,'digest':hashlib.sha256(safe_raw).hexdigest()})
    return permit_identity(request,body),response

class DispatchPermit:
    def __init__(self,permit):
        self.body,self.response=permit
        self.lock=threading.Lock()
        self.used=False

def install_permit(permit):_permit.set(DispatchPermit(permit))
def clear_permit():_permit.set(None)


def read_public_page(actor,task,url):
    from guduu_personal.search import public_page_reader
    public_page_reader.review(actor,task,url)
    try:
        return _pinned_public_get(url)
    except (OSError,http.client.HTTPException,ValueError):
        return {'status':'page_unavailable'}


def render_public_page(actor,task,url):
    """Open the reviewed page in the isolated renderer; its HTML goes through the same reader."""
    from guduu_personal.search import page_render_client, public_page_reader
    public_page_reader.review(actor,task,url,rendered=True)
    try:
        result = page_render_client.render(url)
    except RuntimeError:
        return {'status':'renderer_unavailable'}
    if result['state'] != 'rendered':
        return {'status':{401:'login_required',403:'access_denied'}.get(result.get('http_status'),result['state'])}
    try:
        page = public_page_reader.article(result['html'].encode('utf-8','replace'),'text/html','utf-8')
    except ValueError:
        return {'status':'unsupported_format'}
    return {**page,'rendered':True}


def read_watched_page(host,actor,run,url):
    """GET the one public address in an approved, currently running page routine.

    The owner confirmed this exact address (with a device signature where pairing is
    required), and the request carries nothing else, so each check needs no new card.
    """
    from guduu_personal.billing import task_budget
    from guduu_personal.goals import routines
    with host.database() as c:
        if task_budget.background_scope.get()!='routine' or not routines.page_allowed(host,c,actor,run,url):
            raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
    try:
        return _pinned_public_get(url)
    except (OSError,http.client.HTTPException,ValueError):
        return {'status':'page_unavailable'}


def resolves_public(host):
    """True only when every address the name resolves to on port 443 is public."""
    from guduu_personal.search.public_page_reader import public_ip
    try:
        rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return None
    return bool(rows) and all(public_ip(row[4][0].split('%', 1)[0]) for row in rows)


def _pinned_public_get(url):
    from guduu_personal.search.public_page_reader import address, public_ip, read_response, HEADERS
    import ipaddress
    parts = address(url)
    try:
        host = str(ipaddress.ip_address(parts.hostname))
    except ValueError:
        if '.' not in parts.hostname.strip('.'):
            return {'status':'destination_blocked'}
        host = parts.hostname.rstrip('.') + '.'
    hosts = socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not hosts or not all(public_ip(host[4][0]) for host in hosts):
        return {'status':'destination_blocked'}
    family, kind, protocol, _, endpoint = hosts[0]
    # Connect the validated numeric sockaddr directly; TLS still verifies the original DNS name.
    with socket.socket(family,kind,protocol) as raw:
        raw.settimeout(8)
        raw.connect(endpoint)
        with ssl.create_default_context().wrap_socket(raw,server_hostname=parts.hostname) as tls:
            conn = http.client.HTTPConnection(parts.hostname,443)
            conn.sock = tls
            def expire():
                try:
                    tls.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(12,expire)
            timer.daemon = True
            timer.start()
            try:
                conn.request('GET',(parts.path or '/')+('?' + parts.query if parts.query else ''),headers={**HEADERS,'Host':parts.netloc})
                with conn.getresponse() as response:
                    return read_response(response,url)
            finally:
                timer.cancel()
                conn.close()
