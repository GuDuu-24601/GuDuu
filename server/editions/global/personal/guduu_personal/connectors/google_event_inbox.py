# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Coalesce authenticated Gmail/Calendar change hints for incremental reads."""
import base64
import hashlib
import hmac
import json
import re
import time
import secrets
import uuid

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.exceptions import InvalidSignature

GMAIL = '/personal-ai/google/events/gmail'
CALENDAR = '/personal-ai/google/events/calendar'


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS personal_google_watches(
        source TEXT NOT NULL, route TEXT NOT NULL, actor TEXT NOT NULL, generation TEXT NOT NULL,
        resource TEXT NOT NULL, token_digest TEXT NOT NULL, expires INTEGER NOT NULL,
        high_water INTEGER NOT NULL, pending INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(source,route), UNIQUE(actor,source))""")

    c.execute("""CREATE TABLE IF NOT EXISTS personal_google_watch_attempts(
        actor TEXT NOT NULL, source TEXT NOT NULL, attempt TEXT NOT NULL,
        PRIMARY KEY(actor,source))""")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def forget(c, actor):
    """Remove the owner's watches and attempts, e.g. when Google is disconnected."""
    install(c)
    c.execute('DELETE FROM personal_google_watches WHERE actor=?',(actor,))
    c.execute('DELETE FROM personal_google_watch_attempts WHERE actor=?',(actor,))


def release_stale(app, c, actor, source, route):
    """Drop another owner's watch on this route once that owner's grant is gone."""
    from guduu_personal.connectors import google_connection
    key=digest(route.casefold() if source=='gmail' else route)
    row=c.execute('SELECT actor,generation FROM personal_google_watches WHERE source=? AND route=?',(source,key)).fetchone()
    if not row or row[0]==actor:return
    other=app.account(c,row[0])
    if (other.get('enabled') and google_connection.binding(other)==row[1]
            and google_connection.projection(other).get(source+'_readable')):return
    c.execute('DELETE FROM personal_google_watches WHERE source=? AND route=?',(source,key))


def bind(c, actor, generation, source, route, resource, token, expires, cursor):
    """Persist a provider-acknowledged subscription inside the owner's transaction."""
    if not actor or not generation or type(expires) is not int or expires<=int(time.time()):
        raise ValueError('INVALID_WATCH')
    if source=='gmail':
        if not isinstance(route,str) or '@' not in route or not resource.startswith('projects/'):
            raise ValueError('INVALID_WATCH')
        route=route.casefold()
    elif source=='calendar':
        if not route or not resource or not isinstance(token,str) or len(token)<32:
            raise ValueError('INVALID_WATCH')
    else:
        raise ValueError('INVALID_WATCH')
    if type(cursor) is not int or not 0<=cursor<2**63:raise ValueError('INVALID_CURSOR')
    key=digest(route)
    owner=c.execute('SELECT actor FROM personal_google_watches WHERE source=? AND route=?',(source,key)).fetchone()
    if owner and owner[0]!=actor:raise ValueError('WATCH_ALREADY_BOUND')
    c.execute('DELETE FROM personal_google_watches WHERE actor=? AND source=?',(actor,source))
    c.execute('INSERT INTO personal_google_watches VALUES(?,?,?,?,?,?,?,?,0)',
              (source,key,actor,generation,resource,digest(token),expires,cursor))


def decoded(value):
    return base64.b64decode(value+'='*(-len(value)%4),altchars=b'-_',validate=True)


def authenticate(header, config, now):
    # Operator-supplied current Google verification keys; unknown rotation fails closed.
    try:
        if not isinstance(header,str) or len(header)>8192 or not header.startswith('Bearer '):return False
        encoded,claims,signature=header[7:].split('.')
        data=json.loads(decoded(encoded))
        if data['alg']!='RS256':return False
        key=serialization.load_pem_public_key(config['pubsub_public_keys'][data['kid']].encode())
        if not isinstance(key,rsa.RSAPublicKey) or key.key_size<2048:return False
        key.verify(decoded(signature),(encoded+'.'+claims).encode('ascii'),padding.PKCS1v15(),hashes.SHA256())
        v=json.loads(decoded(claims))
        return (v['iss'] in ('https://accounts.google.com','accounts.google.com')
                and v['aud']==config['pubsub_audience'] and v['email']==config['pubsub_service_account']
                and v['email_verified'] is True and type(v['iat']) is int and type(v['exp']) is int
                and now-3600<=v['iat']<=now+30 and now<v['exp']<=v['iat']+3660)
    except (ValueError,KeyError,TypeError,AttributeError,InvalidSignature):
        return False


def receive(app,request,source):
    from guduu_personal.connectors import google_connection
    now=int(time.time())
    if source=='gmail':
        cfg=google_connection.config() or {}
        if not authenticate(request.headers.get('Authorization',''),cfg,now):
            raise app.Rejected('INVALID_EVENT',403)
        raw=request.stream.read(16385)
        if len(raw)>16384:raise app.Rejected('EVENT_TOO_LARGE',413)
        try:
            envelope=json.loads(raw)
            event=json.loads(base64.b64decode(envelope['message']['data'],validate=True))
            route=event['emailAddress'].casefold()
            resource=envelope['subscription']
            seq=str(event['historyId'])
        except (ValueError,TypeError,AttributeError,KeyError):
            raise app.Rejected('INVALID_EVENT') from None
        token=''
    else:
        headers=request.headers
        if headers.get('X-Goog-Resource-State') not in ('sync','exists','not_exists'):raise app.Rejected('INVALID_EVENT')
        route=headers.get('X-Goog-Channel-ID','')
        resource=headers.get('X-Goog-Resource-ID','')
        token=headers.get('X-Goog-Channel-Token','')
        seq=headers.get('X-Goog-Message-Number','')
    if not re.fullmatch('[0-9]{1,19}',seq) or int(seq)>=2**63 or not route or len(route)>320:
        raise app.Rejected('INVALID_EVENT')
    with app.database() as c:
        key=digest(route)
        row=c.execute('SELECT actor,generation,resource,token_digest,expires FROM personal_google_watches WHERE source=? AND route=?',
                      (source,key)).fetchone()
        if not row:return {}
        actor,generation,expected,secret,expires=row
        if expected!=resource or not hmac.compare_digest(secret,digest(token)):
            raise app.Rejected('INVALID_EVENT',403)
        account=app.account(c,actor)
        permission='gmail_readable' if source=='gmail' else 'calendar_readable'
        if (expires<=now or not account.get('enabled') or google_connection.binding(account)!=generation
                or not google_connection.projection(account).get(permission)):
            return {}
        if source=='calendar' and request.headers['X-Goog-Resource-State']=='sync':return {}
        c.execute('UPDATE personal_google_watches SET high_water=?,pending=1 WHERE source=? AND route=? AND high_water<?',
                  (int(seq),source,key,int(seq)))
    return {}

def configure(app,actor,body):
    """Opt in through the authenticated API; ambiguous writes are never replayed."""
    from guduu_personal.connectors import google_connection as google
    from guduu_personal.privacy import privacy_http as http
    if (set(body)!={'action','revision','source','enabled'} or body['source'] not in ('gmail','calendar')
            or type(body['enabled']) is not bool):
        raise app.Rejected('INVALID_REQUEST')
    source=body['source']
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    if not body['enabled']:
        with app.database() as c:
            c.execute('DELETE FROM personal_google_watches WHERE actor=? AND source=?',(actor,source))
            c.execute('DELETE FROM personal_google_watch_attempts WHERE actor=? AND source=?',(actor,source))
        return {'enabled':False}
    cfg=google.config() or {}
    if source=='gmail' and not all(cfg.get(k) for k in ('pubsub_topic','pubsub_subscription','pubsub_service_account',
                                                        'pubsub_audience','pubsub_public_keys')):
        raise app.Rejected('EVENTS_UNAVAILABLE',503)
    token,generation=google.access(app,actor)
    attempt=str(uuid.uuid4())
    with app.database() as c:
        account=app.account(c,actor)
        if (not account.get('enabled') or google.binding(account)!=generation
                or not google.projection(account).get(source+'_readable')):
            raise app.Rejected('GOOGLE_PERMISSION_REQUIRED',403)
        email=account['google_connection']['email']
        active=c.execute('SELECT expires FROM personal_google_watches WHERE actor=? AND source=? AND generation=?',
                         (actor,source,generation)).fetchone()
        if active and active[0]>time.time():return {'enabled':True,'expires':active[0]}
        if not c.execute('INSERT OR IGNORE INTO personal_google_watch_attempts VALUES(?,?,?)',
                         (actor,source,attempt)).rowcount:raise app.Rejected('WATCH_REQUIRES_REVIEW',409)
    if source=='calendar':
        route=attempt
        secret=secrets.token_urlsafe(32)
        url='https://www.googleapis.com/calendar/v3/calendars/primary/events/watch'
        payload={'id':route,'type':'web_hook','address':'https://app.guduu.co'+CALENDAR,'token':secret}
    else:
        route=email
        secret=''
        url='https://gmail.googleapis.com/gmail/v1/users/me/watch'
        payload={'topicName':cfg['pubsub_topic'],'labelIds':['INBOX'],'labelFilterBehavior':'include'}
    try:
        with http.Client(timeout=10,trust_env=False,follow_redirects=False) as client:
            response=client.post(url,json=payload,headers={'Authorization':'Bearer '+token})
            response.raise_for_status()
            receipt=response.json()
        expires=int(receipt['expiration'])//1000
        if source=='calendar':
            if receipt['id']!=route or not isinstance(receipt['resourceId'],str):raise ValueError()
            resource=receipt['resourceId']
            cursor=0
        else:
            resource=cfg['pubsub_subscription']
            cursor=int(receipt['historyId'])
    except http.HTTPStatusError:
        # Google answered with an error status: no subscription was created, so
        # this attempt is closed and the owner may try again.
        with app.database() as c:
            c.execute('DELETE FROM personal_google_watch_attempts WHERE actor=? AND source=? AND attempt=?',(actor,source,attempt))
        raise app.Rejected('WATCH_NOT_CONFIRMED',409) from None
    except (ValueError,KeyError,TypeError,http.HTTPError,RuntimeError):
        # No response or an unreadable receipt is ambiguous and is not resent;
        # disabling events clears the attempt for review.
        raise app.Rejected('WATCH_NOT_CONFIRMED',409) from None
    error=None
    with app.database() as c:
        current=c.execute('SELECT attempt FROM personal_google_watch_attempts WHERE actor=? AND source=?',(actor,source)).fetchone()
        if not current or current[0]!=attempt:raise app.Rejected('CONNECTION_CHANGED',409)
        if google.binding(app.account(c,actor))!=generation or app.identify()!=actor:error='CONNECTION_CHANGED'
        else:
            release_stale(app,c,actor,source,route)
            try:bind(c,actor,generation,source,route,resource,secret,expires,cursor)
            except ValueError as exc:error=str(exc) if str(exc)=='WATCH_ALREADY_BOUND' else 'WATCH_NOT_CONFIRMED'
        c.execute('DELETE FROM personal_google_watch_attempts WHERE actor=? AND source=? AND attempt=?',(actor,source,attempt))
    if error:raise app.Rejected(error,409)
    return {'enabled':True,'expires':expires}
