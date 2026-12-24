# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only tools. No shell, credentials, redirects to private networks or model URLs."""
import ast
import hashlib
import html
from html.parser import HTMLParser
import http.client
import ipaddress
import math
import operator
import socket
import ssl
import threading
from urllib.parse import urlsplit, urljoin


class ToolError(ValueError):
    pass


def calculate(expression):
    if not isinstance(expression,str) or len(expression)>1000:raise ToolError('expression_too_large')
    operators={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
               ast.Div:operator.truediv,ast.Mod:operator.mod,ast.Pow:operator.pow}
    tree=ast.parse(expression,mode='eval')
    if sum(1 for _ in ast.walk(tree))>120:raise ToolError('expression_too_large')
    def evaluate(n):
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):v=n.value
        elif isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
            v=evaluate(n.operand)*(1 if isinstance(n.op,ast.UAdd) else -1)
        elif isinstance(n,ast.BinOp) and type(n.op) in operators:
            a,b=evaluate(n.left),evaluate(n.right)
            if isinstance(n.op,ast.Pow) and (abs(b)>100 or abs(a)>1e12):raise ToolError('calculation_limit')
            v=operators[type(n.op)](a,b)
        else:raise ToolError('arithmetic_only')
        if type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1e100:raise ToolError('calculation_limit')
        return v
    try:return str(evaluate(tree.body))
    except (ArithmeticError,OverflowError):raise ToolError('invalid_calculation') from None


class Text(HTMLParser):
    def __init__(self):super().__init__();self.hidden=0;self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag in {'script','style','noscript','svg'}:self.hidden+=1
    def handle_endtag(self,tag):
        if tag in {'script','style','noscript','svg'}:self.hidden=max(0,self.hidden-1)
    def handle_data(self,data):
        if not self.hidden and data.strip():self.parts.append(data.strip())


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ip):
        super().__init__(host,timeout=8,context=ssl.create_default_context());self.ip=ip;self.guard_socket=None;self.timed_out=threading.Event()
    def interrupt(self):
        self.timed_out.set()
        if self.guard_socket is not None:
            try:self.guard_socket.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            self.guard_socket.close()
    def connect(self):
        raw=socket.create_connection((self.ip,443),timeout=self.timeout)
        try:
            self.guard_socket=raw
            self.sock=self._context.wrap_socket(raw,server_hostname=self.host);self.guard_socket=self.sock
        except BaseException:raw.close();raise


def read_url(url, allowed):
    if url not in allowed:raise ToolError('url_not_supplied_by_user')
    origin=url
    for _ in range(3):
        p=urlsplit(url)
        if (p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443)
                or len(url)>2000 or any(ord(x)<33 for x in url)):raise ToolError('public_https_only')
        ips={x[4][0] for x in socket.getaddrinfo(p.hostname,443,type=socket.SOCK_STREAM)}
        if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):raise ToolError('public_https_only')
        conn=PinnedHTTPS(p.hostname,sorted(ips)[0])
        deadline=threading.Timer(15,conn.interrupt);deadline.daemon=True;deadline.start()
        try:
            conn.request('GET',(p.path or '/')+('?' + p.query if p.query else ''),headers={'User-Agent':'GuDuu-TaskReader/1.0','Accept':'text/html,text/plain','Accept-Encoding':'identity'})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308):
                new=urljoin(url,response.getheader('Location',''))
                # Only same-origin redirects; no credentials, cookies or query synthesis.
                if urlsplit(new).netloc!=urlsplit(origin).netloc:raise ToolError('cross_origin_redirect')
                url=new;continue
            if response.status!=200:raise ToolError('page_unavailable')
            mime=response.getheader('Content-Type','').split(';')[0].strip().lower()
            if mime not in {'text/html','text/plain'}:raise ToolError('unsupported_page_type')
            raw=response.read(262145)
            if conn.timed_out.is_set():raise ToolError('page_deadline')
            if len(raw)>262144:raise ToolError('page_too_large')
        finally:deadline.cancel();conn.close()
        value=raw.decode('utf-8',errors='replace')
        if mime=='text/html':
            parser=Text();parser.feed(value);value='\n'.join(parser.parts)
        value=html.unescape(value)
        return {'source':url,'content':value[:9000], 'truncated':len(value)>9000,
                'sha256':hashlib.sha256(raw).hexdigest()}
    raise ToolError('redirect_limit')
