# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in GitHub private-repository delivery. No merge, update-ref or release API."""
import json
import re
from urllib.parse import quote,urlencode
from guduu_editions.files import read_operator_file

class DeliveryUnavailable(RuntimeError): pass

class GitHubTarget:
    def __init__(self,config,transport=None):
        required={'id','repository','repository_id','base_branch','branch_prefix','version'}
        if type(config) is not dict or set(config) not in (required|{'token_file'}, required|{'github_app'}):raise ValueError('Explicit GitHub target required')
        for k in ('id','version'):
            if type(config[k]) is not str or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',config[k]):raise ValueError('Invalid target')
        if type(config['repository']) is not str or not re.fullmatch('[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+',config['repository']):raise ValueError('Invalid repository')
        if type(config['repository_id']) is not int or config['repository_id']<=0:raise ValueError('Immutable repository ID required')
        for k in ('base_branch','branch_prefix'):
            v=config[k]
            if type(v) is not str or not re.fullmatch('[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*',v) or len(v)>100:raise ValueError('Invalid branch scope')
        self.config=dict(config)
        if 'github_app' in config:
            from .github_installation import InstallationToken
            credentials=InstallationToken(config['github_app'],config['repository_id'])
            self.transport=transport or GitHubTransport(token_provider=credentials)
        else:
            self.transport=transport or GitHubTransport(config['token_file'])
        self.root='/repos/'+config['repository']

    def describe(self):
        return {k:self.config[k] for k in ('id','repository','repository_id','base_branch','branch_prefix','version')}

    def branch(self,identity):
        if not re.fullmatch('[a-f0-9]{32}',identity):raise DeliveryUnavailable()
        return self.config['branch_prefix']+'/'+identity

    def _request(self,method,path,data=None):
        return self.transport.request(method,self.root+path,data)

    def _guard(self,value):
        if value['target']!=self.describe() or value['branch']!=self.branch(value['bundle']['id']):raise DeliveryUnavailable()
        repo=self._request('GET','')
        if (repo.get('id')!=self.config['repository_id'] or repo.get('full_name','').lower()!=self.config['repository'].lower() or
                repo.get('private') is not True or repo.get('archived') is not False or repo.get('disabled',False)):
            raise DeliveryUnavailable()

    def _head(self,branch):
        result=self._request('GET','/git/ref/heads/'+quote(branch,safe=''))
        if result is None:return None
        if result.get('ref')!='refs/heads/'+branch or result.get('object',{}).get('type')!='commit':raise DeliveryUnavailable()
        sha=result['object'].get('sha')
        if type(sha) is not str or not re.fullmatch('[a-f0-9]{40}',sha):raise DeliveryUnavailable()
        return sha

    def publish(self,value):
        self._guard(value);bundle=value['bundle'];branch=value['branch']
        if self._head(self.config['base_branch'])!=bundle['base'] or self._head(branch) is not None:return {'status':'conflict'}
        base=self._request('GET','/git/commits/'+bundle['base'])
        if base.get('sha')!=bundle['base'] or base.get('tree',{}).get('sha')!=bundle['base_tree']:raise DeliveryUnavailable()
        tree=self._request('POST','/git/trees',{'base_tree':bundle['base_tree'],'tree':bundle['changes']})
        if tree.get('sha')!=bundle['tree']:raise DeliveryUnavailable()
        author={'name':'GuDuu','email':'noreply@guduu.invalid','date':bundle['date']}
        commit=self._request('POST','/git/commits',dict(message=bundle['message'],tree=bundle['tree'],parents=[bundle['base']],author=author,committer=author))
        if commit.get('sha')!=bundle['commit']:raise DeliveryUnavailable()
        # Recheck immediately before exposing the new branch. The base may still
        # change after this check; a PR remains a review request, never a merge.
        self._guard(value)
        if self._head(self.config['base_branch'])!=bundle['base']:return {'status':'conflict'}
        result=self._request('POST','/git/refs',{'ref':'refs/heads/'+branch,'sha':bundle['commit']})
        if result.get('ref')!='refs/heads/'+branch or result.get('object',{}).get('sha')!=bundle['commit']:raise DeliveryUnavailable()
        return self.inspect(value,pr_expected=False)

    def _pr(self,value,item):
        bundle=value['bundle'];number=item.get('number')
        if (type(number) is not int or number<=0 or item.get('draft') is not True or item.get('state')!='open' or
                item.get('head',{}).get('ref')!=value['branch'] or item.get('head',{}).get('sha')!=bundle['commit'] or
                item.get('head',{}).get('repo',{}).get('id')!=self.config['repository_id'] or
                item.get('base',{}).get('ref')!=self.config['base_branch'] or
                item.get('base',{}).get('repo',{}).get('id')!=self.config['repository_id'] or
                item.get('body')!=self._body(value)):
            raise DeliveryUnavailable()
        url='https://github.com/'+self.config['repository']+'/pull/'+str(number)
        if item.get('html_url')!=url:raise DeliveryUnavailable()
        return {'status':'draft_pr','pr':{'number':number,'url':url}}

    def _body(self,value):
        return 'GuDuu private project delivery. Review before merging.\n\nGuDuu-Delivery: '+value['bundle']['id']+'\nCommit: '+value['bundle']['commit']

    def _find_pr(self,value):
        query=urlencode({'state':'all','head':self.config['repository'].split('/')[0]+':'+value['branch'],'base':self.config['base_branch'],'per_page':100})
        items=self._request('GET','/pulls?'+query)
        if type(items) is not list or len(items)>1:raise DeliveryUnavailable()
        return self._pr(value,items[0]) if items else None

    def open_pr(self,value):
        self._guard(value)
        if self._head(value['branch'])!=value['bundle']['commit'] or self._head(self.config['base_branch'])!=value['bundle']['base']:
            return {'status':'conflict'}
        existing=self._find_pr(value)
        if existing:return existing
        item=self._request('POST','/pulls',dict(title=value['title'],head=value['branch'],base=self.config['base_branch'],body=self._body(value),draft=True,maintainer_can_modify=False))
        return self._pr(value,item)

    def inspect(self,value,*,pr_expected):
        self._guard(value)
        head=self._head(value['branch'])
        if head is None:return {'status':'pr_uncertain' if pr_expected else 'uncertain'}
        if head!=value['bundle']['commit']:return {'status':'conflict'}
        if pr_expected:return self._find_pr(value) or {'status':'pr_uncertain'}
        return {'status':'branch_created'}


class GitHubTransport:
    """Fixed public host, bounded direct TLS, no redirects/proxies/retries."""
    def __init__(self,token_file=None,*,token_provider=None):
        if (token_file is None)==(token_provider is None):raise ValueError('One credential source required')
        self.token_file,self.token_provider=token_file,token_provider

    def request(self,method,path,data=None):
        if method not in {'GET','POST'} or not path.startswith('/repos/') or any(ord(c)<32 for c in path):raise DeliveryUnavailable()
        try:
            token=self.token_provider() if self.token_provider else read_operator_file(self.token_file,8192).decode().strip()
            return github_request(method,path,data,token)
        except Exception:raise DeliveryUnavailable() from None


def github_request(method,path,data,token):
    import http.client,ipaddress,socket,ssl,threading,time
    raw=secured=connection=timer=None
    deadline=time.monotonic()+30
    def remaining():
        value=deadline-time.monotonic()
        if value<=0:raise DeliveryUnavailable()
        return min(value,10)
    try:
        if method not in {'GET','POST'} or any(ord(c)<32 for c in path):raise DeliveryUnavailable()
        if type(token) is not str or not re.fullmatch('[A-Za-z0-9_.-]+',token):raise DeliveryUnavailable()
        body=None if data is None else json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        if body and len(body)>2*1024*1024:raise DeliveryUnavailable()
        addresses=socket.getaddrinfo('api.github.com',443,type=socket.SOCK_STREAM)
        if not addresses:raise DeliveryUnavailable()
        for family,kind,proto,_,address in addresses:
            ip=ipaddress.ip_address(address[0])
            if family not in (socket.AF_INET,socket.AF_INET6) or not ip.is_global or ip.is_multicast or (isinstance(ip,ipaddress.IPv6Address) and (ip.sixtofour or ip.teredo)):raise DeliveryUnavailable()
        family,kind,proto,_,address=addresses[0]
        raw=socket.socket(family,kind,proto);raw.settimeout(remaining());raw.connect(address)
        secured=ssl.create_default_context().wrap_socket(raw,server_hostname='api.github.com');secured.settimeout(remaining())
        def interrupt():
            try:secured.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        timer=threading.Timer(max(0,deadline-time.monotonic()),interrupt);timer.daemon=True;timer.start()
        connection=http.client.HTTPSConnection('api.github.com',timeout=remaining());connection.auto_open=0;connection.sock=secured
        connection.request(method,path,body,{'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json','Accept-Encoding':'identity','Connection':'close','User-Agent':'GuDuu-project-delivery'})
        response=connection.getresponse()
        if response.status==404 and method=='GET':return None
        if response.status not in (200,201) or response.getheader('Content-Encoding','identity')!='identity' or response.getheader('Content-Type','').split(';')[0]!='application/json':raise DeliveryUnavailable()
        parts=[];size=0
        while not response.isclosed():
            secured.settimeout(remaining());part=response.read1(min(65536,2*1024*1024+1-size))
            if not part:break
            parts.append(part);size+=len(part)
            if size>2*1024*1024:raise DeliveryUnavailable()
        remaining()
        return json.loads(b''.join(parts))
    except Exception:raise DeliveryUnavailable() from None
    finally:
        if timer:timer.cancel();timer.join()
        if connection:connection.close()
        if secured:secured.close()
        if raw:raw.close()
