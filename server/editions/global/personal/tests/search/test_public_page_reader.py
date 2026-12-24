# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import email.message
import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guduu_personal.search import public_page_reader as pages
from guduu_personal.search import authorized_read_tools
from guduu_personal.privacy import privacy_boundary
from guduu_personal.privacy import privacy_tasks
from guduu_personal.billing import task_budget


class Response(io.BytesIO):
    def __init__(self, raw, mime='text/html', status=200, **headers):
        super().__init__(raw)
        self.status = status
        self.headers = email.message.Message()
        self.headers['Content-Type'] = mime
        for name,value in headers.items():
            self.headers[name] = value

    def getheader(self,name,default=None):
        return self.headers.get(name,default)


class Pages(unittest.TestCase):
    url = 'https://example.org/news'

    def test_exact_owner_links(self):
        self.assertEqual(pages.links('讀 ('+self.url+'#section)，然後總結。'),[self.url])
        self.assertEqual(pages.links('https://[broken https://user@example.org:443/path'),[])

    def test_passages_preserve_inline_text_and_drop_chrome(self):
        raw = '<head><title>Noise</title></head><nav>Menu</nav><p>價格 <b>24</b> 元。</p><p hidden>private</p><p>A &amp; B</p>'
        result = pages.read_response(Response(raw.encode()),self.url)
        self.assertEqual(result['paragraphs'],[{'id':'P1','text':'價格 24 元。'},{'id':'P2','text':'A & B'}])
        self.assertEqual(result['paragraph_count'],2)
        self.assertEqual(len(result['sha256']),64)
        self.assertFalse(result['excerpted'])

    def test_reference_is_bound_to_actual_snapshot(self):
        key=pages.citation_key(self.url,'a'*64)
        page={'source':self.url,'status':'read','citation_key':key,'read_at':'2026-12-06T10:00:00+00:00',
              'paragraphs':[{'id':'P1','text':'24 credits'}]}
        result=pages.cite('Price [[web:'+key+':P1]]. [[web:fake:P9]]',{'page:x':{'payload':page}})
        for term in (self.url,'P1','24 credits',page['read_at'],'#:~:text=24%20credits'):
            self.assertIn(term,result)
        self.assertNotIn('P9',result)
        self.assertNotIn('Price',result)
        valid=pages.cite('Price [[web:'+key+':P1]].',{'page:x':{'payload':page}})
        self.assertTrue(valid.startswith('Price '))
        self.assertEqual(pages.cite('[[web:'+key+':P1]]',{}),'[?]')

    def test_prefers_semantic_article(self):
        raw=b'<p>menu</p><main><article><p>Claim</p></article></main><p>Related links</p>'
        self.assertEqual(pages.read_response(Response(raw),self.url)['paragraphs'],[{'id':'P1','text':'Claim'}])

    def test_text_fragment_does_not_end_mid_word(self):
        start = 'A ' * 76
        line = start + 'documentation examples'
        excerpt, anchored = pages.citation_excerpt(line)
        self.assertTrue(anchored)
        self.assertEqual(excerpt,start.rstrip())
        self.assertEqual(pages.citation_excerpt('a'*160+' next'),('a'*160,True))
        self.assertEqual(pages.citation_excerpt('例'*140+'。'+'文'*25),('例'*140+'。',True))
        self.assertEqual(pages.citation_excerpt('z'*180),('z'*180,True))
        self.assertEqual(pages.citation_excerpt('z'*480),('z'*160,False))

    def test_limits(self):
        result=pages.read_response(Response(('x'*900+'\nline'*9).encode(),'text/plain'),self.url)
        self.assertTrue(result['excerpted'])
        self.assertEqual(len(result['paragraphs']),10)
        self.assertEqual(len(result['paragraphs'][0]['text']),480)
        for response,status in ((Response(b'x'*(pages.MAX_ARTICLE_BYTES+1)),'page_too_large'),
                                (Response(b'x','application/pdf'),'unsupported_format'),
                                (Response(b'\xff'),'unsupported_encoding'),
                                (Response(b'<script>only JS</script>'),'no_readable_text')):
            self.assertEqual(pages.read_response(response,self.url),{'status':status})

    def test_denied_pages_never_supply_passages(self):
        for response,status in ((Response(b'private',status=401),'login_required'),
                                (Response(b'private',status=403),'access_denied'),
                                (Response(b'<input type=password><p>sign in</p>'),'login_required')):
            result = pages.read_response(response,self.url)
            self.assertEqual(result['status'],status)
            self.assertNotIn('paragraphs',result)

    def test_redirect_requires_new_owner_link(self):
        for location,status in (('/article','redirect_requires_new_link'),('https://example.net','redirect_blocked')):
            response = Response(b'not the article',status=302,Location=location)
            self.assertEqual(pages.read_response(response,self.url)['status'],status)

    def test_reject_all_destinations_if_any_dns_answer_is_nonpublic(self):
        for ip in ('127.0.0.1','10.0.0.1','169.254.1.2','224.0.0.1','::1','fe80::1','::ffff:127.0.0.1','64:ff9b::7f00:1'):
            self.assertFalse(pages.public_ip(ip),ip)
            hosts=[(2,1,0,'',(a,443)) for a in ('1.1.1.1',ip)]
            with patch.object(privacy_boundary.socket,'getaddrinfo',return_value=hosts),patch.object(privacy_boundary.socket,'socket') as sock:
                self.assertEqual(privacy_boundary._pinned_public_get(self.url)['status'],'destination_blocked')
                sock.assert_not_called()

    def test_owner_task_cache_and_no_tool_created_url(self):
        reader=authorized_read_tools.Reads(None,'owner','task','thread',{'text':self.url})
        reader.check=Mock()
        reader.save=lambda key,result:reader.results.update({key:result})
        with patch.object(pages,'read',return_value={'source':self.url}) as read:
            with self.assertRaisesRegex(ValueError,'not_supplied'):
                reader.public_page({'url':self.url+'?private'})
            for _ in range(2):
                self.assertEqual(reader.public_page({'url':self.url}),{'source':self.url})
            read.assert_called_once_with('owner','task',self.url)

    def test_read_later_paragraphs_on_same_snapshot(self):
        reader=authorized_read_tools.Reads(None,'owner','task','thread',{'text':self.url})
        reader.check=Mock()
        reader.save=lambda key,result:reader.results.update({key:result})
        result=pages.read_response(Response(b'one\ntwo\nthree\nfour\nfive\nsix','text/plain'),self.url)
        with patch.object(pages,'read',return_value=result) as read:
            self.assertEqual(reader.public_page({'url':self.url})['next_start'],6)
            second=reader.public_page({'url':self.url,'start':'6'})
            self.assertEqual(second['paragraphs'],[{'id':'P6','text':'six'}])
            self.assertIsNone(second['next_start'])
            read.assert_called_once()

    def test_pause_or_invalid_receipt_before_network(self):
        from guduu_personal.privacy import privacy_boundary as b
        host=SimpleNamespace(ROOT='/fixture')
        token=task_budget.begin(host,'owner','task')
        self.addCleanup(task_budget.end,token)
        b.bind_actor('owner',host.ROOT)
        self.addCleanup(b.clear_scope)
        with (patch.object(b,'required',return_value=True),patch('guduu_personal.privacy.privacy_pairing.required',return_value=True),
              patch.object(privacy_boundary,'_pinned_public_get') as network,patch.object(task_budget,'ensure_dispatch'),
              patch.object(privacy_tasks,'preflight_body',side_effect=privacy_tasks.PrivacyPause({})) as prepare):
            with self.assertRaises(privacy_tasks.PrivacyPause):
                pages.read('owner','task',self.url)
            payload=prepare.call_args.args[0]['payload']
            prepare.side_effect=None
            prepare.return_value={'id':'a','digest':'d','payload':payload}
            with patch.object(b,'gateway',return_value={'id':'b','digest':'d','payload':payload}):
                with self.assertRaisesRegex(RuntimeError,'RECEIPT_INVALID'):
                    pages.read('owner','task',self.url)
            network.assert_not_called()
            with patch.object(b,'gateway',return_value=prepare.return_value):
                network.return_value={'status':'read','sha256':'a'*64}
                value=pages.read('owner','task',self.url)
                self.assertEqual(value['source'],self.url)
                self.assertTrue(value['read_at'].endswith('+00:00'))
