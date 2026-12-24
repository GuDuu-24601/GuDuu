# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Node-scoped HTTPS verification mail; SMTP credentials stay on the platform."""
from __future__ import annotations
import http.client
import json
import re
import ssl
from urllib.parse import urlsplit
from uuid import uuid4
from guduu_editions.files import read_operator_file


class RelayMailDelivery:
    def __init__(self, path):
        cfg=json.loads(read_operator_file(path))
        if set(cfg)!={'node_id','endpoint','token_path'}:
            raise ValueError('INVALID_MAIL_RELAY_CONFIG')
        url=urlsplit(cfg['endpoint'])
        if (not re.fullmatch('[a-z0-9][a-z0-9-]{0,62}',cfg['node_id']) or url.scheme!='https'
                or not url.hostname or url.port not in (None,443) or url.username or url.password
                or url.query or url.fragment or url.path!='/api/oem-nodes/'+cfg['node_id']+'/mail/verification'):
            raise ValueError('INVALID_MAIL_RELAY_ENDPOINT')
        token=read_operator_file(cfg['token_path']).decode().strip()
        if not re.fullmatch('[A-Za-z0-9_-]{43}',token):raise ValueError('INVALID_MAIL_RELAY_CREDENTIAL')
        self.config,self.url,self.token=cfg,url,token

    def send_verification(self, channel, to, code, purpose):
        if (channel!='email' or purpose!='login' or not isinstance(to,str)
                or not re.fullmatch(r'[^@\s<>]{1,64}@[^@\s<>]+\.[^@\s<>]+',to)
                or len(to)>254 or not re.fullmatch('[0-9]{6}',code)):
            raise ValueError('INVALID_VERIFICATION_MAIL')
        body=json.dumps({'version':1,'request_id':str(uuid4()),'node_id':self.config['node_id'],
                         'to':to,'code':code,'purpose':purpose}).encode()
        conn=http.client.HTTPSConnection(self.url.hostname,self.url.port,timeout=20,context=ssl.create_default_context())
        try:
            conn.request('POST',self.url.path,body,{'Authorization':'Bearer '+self.token,
                         'Content-Type':'application/json','Accept':'application/json'})
            response=conn.getresponse();raw=response.read(4097)
            if response.status!=200 or len(raw)>4096 or json.loads(raw)!={'accepted':True}:
                raise RuntimeError('MAIL_DELIVERY_UNCONFIRMED')
        except Exception:
            # Do not log recipient, code, credential or upstream response. An
            # unknown transport outcome is never retried automatically.
            raise RuntimeError('MAIL_DELIVERY_UNCONFIRMED') from None
        finally:conn.close()
