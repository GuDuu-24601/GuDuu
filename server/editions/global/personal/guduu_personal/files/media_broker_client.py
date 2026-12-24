# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed local UNIX conversion protocol. No IP sockets, host paths or commands."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
from guduu_personal.privacy import privacy_mode
import struct

LIMIT=5_600_000

def receive(stream):
    def exact(n):
        out=bytearray()
        while len(out)<n:
            part=stream.recv(n-len(out))
            if not part:raise ValueError('MEDIA_BROKER_PROTOCOL')
            out.extend(part)
        return bytes(out)
    size=struct.unpack('!I',exact(4))[0]
    if not 0<size<=LIMIT:raise ValueError('MEDIA_BROKER_PROTOCOL')
    return json.loads(exact(size))

def send(stream,value):
    raw=json.dumps(value,separators=(',',':')).encode()
    if len(raw)>LIMIT:raise ValueError('MEDIA_BROKER_PROTOCOL')
    stream.sendall(struct.pack('!I',len(raw))+raw)

def configured():
    return Path(privacy_mode.broker_path('media')).is_absolute()

def convert(raw,kind,edits):
    path=privacy_mode.broker_path('media')
    if not Path(path).is_absolute() or kind not in ('wav','mp4') or not 0<len(raw)<=4_000_000:raise RuntimeError('MEDIA_BROKER_UNAVAILABLE')
    try:
        info=os.lstat(path)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600:raise ValueError()
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as stream:
            stream.settimeout(75);stream.connect(path)
            send(stream,{'schema':'guduu-media-v1','format':kind,'data':base64.b64encode(raw).decode(),'source_digest':hashlib.sha256(raw).hexdigest(),'edits':edits})
            result=receive(stream)
        if result.get('schema')!='guduu-media-v1' or result.get('source_digest')!=hashlib.sha256(raw).hexdigest() or result.get('format')!=kind:raise ValueError()
        media=base64.b64decode(result['data'],validate=True)
        if not 0<len(media)<=4_000_000 or hashlib.sha256(media).hexdigest()!=result['digest']:raise ValueError()
        if kind=='wav' and not (media[:4]==b'RIFF' and media[8:12]==b'WAVE'):raise ValueError()
        if kind=='mp4' and media[4:8]!=b'ftyp':raise ValueError()
        if result.get('mime')!={'wav':'audio/wav','mp4':'video/mp4'}[kind] or result.get('external_send_permit') is not False:raise ValueError()
        if type(result.get('duration')) not in (int,float) or not 0<result['duration']<=30:raise ValueError()
        return result
    except (OSError,ValueError,KeyError,TypeError):raise RuntimeError('MEDIA_BROKER_UNAVAILABLE') from None
