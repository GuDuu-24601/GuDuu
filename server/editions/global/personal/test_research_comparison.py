# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import hashlib
from guduu_personal.search import public_page_reader as pages
from test_public_page_reader import Response


class Comparison(unittest.TestCase):
    urls = ['https://one.example/report','https://two.example/report']
    def page(self, i, text):
        url=self.urls[i]
        digest=hashlib.sha256(text.encode()).hexdigest()
        return dict(status='read',source=url,read_at='2026-12-06T12:00:00+00:00',sha256=digest,
                    paragraphs=[{'id':'P1','text':text}],citation_key=pages.citation_key(url,digest))
    def test_conflicting_quotes_remain_traceable(self):
        a=self.page(0,'Price 12 EUR.');b=self.page(1,'Price 14 EUR.')
        b['source_dates']={'modified':['2026-11-12']}
        results={'page:a':{'payload':a},'page:b':{'payload':b}}
        msg='They disagree: '+' vs '.join('[[web:'+p['citation_key']+':P1]]' for p in (a,b))
        reply=pages.cite(msg,results,self.urls)
        for term in ('They disagree','12 EUR','14 EUR',*self.urls,'modified 2026-11-12',a['read_at']):
            self.assertIn(term,reply)
        for bad in (msg.replace(b['citation_key'],'fake'),msg.split(' vs ')[0],
                    msg+' [invented](//unknown.example)'):
            out=pages.cite(bad,results,self.urls)
            self.assertNotIn('They disagree',out)
            self.assertNotIn('unknown.example',out)
            self.assertIn('14 EUR',out)
    def test_missing_denied_and_duplicate_pages(self):
        a=self.page(0,'Shared text');b=self.page(1,'Shared text')
        results={'page:a':{'payload':a}}
        for status,page in [('not_read',None),('access_denied',dict(source=self.urls[1],status='access_denied',read_at=a['read_at'])),('= S1',b)]:
            if page:results['page:b']={'payload':page}
            answer=pages.cite('Both independently verify it [[web:'+a['citation_key']+':P1]]',results,self.urls)
            self.assertNotIn('independently',answer)
            self.assertIn('S2: '+status,answer)
    def test_large_article_and_visible_publication_conflict(self):
        raw=(b'<html><head><meta property="article:published_time" content="2021-01-12T14:25:41-0500">'
             b'<style>'+b' '*300000+b'</style></head><body><main><p>Measured anomaly 0.98 C.</p>'
             b'<h3>Published</h3><div>January 14, 2021</div></main></body></html>')
        result=pages.read_response(Response(raw),self.urls[0])
        self.assertEqual(result['status'],'read')
        dates=result['source_dates']
        self.assertEqual(dates['published'],['2021-01-14'])
        self.assertEqual(dates['publication_paragraphs'],['P3'])
        self.assertTrue(dates['publication_conflict'])
        a=dict(result,source=self.urls[0],citation_key='k',read_at='2026-12-06T00:00Z')
        reply=pages.cite('Report [[web:k:P1]]',{'page:a':{'payload':a}},[self.urls[0]])
        for term in ('published 2021-01-14','publication date conflict','metadata 2021-01-12','Measured anomaly'):
            self.assertIn(term,reply)

    def test_matching_days_and_unlabelled_dates(self):
        dates={'published':['2021-01-14T09:00:00Z']}
        self.assertNotIn('publication_conflict',pages.reconcile_dates(dates,['Published: January 14, 2021']))
        self.assertEqual(pages.reconcile_dates({},['Updated','January 12, 2021','January 14, 2021']),{})
        self.assertEqual(pages.reconcile_dates({},['Published','February 30, 2021']),{})

    def test_only_valid_declared_head_dates(self):
        raw=b'''<html><head><meta property="article:published_time" content="2025-02-30">
        <meta property="article:modified_time" content="2026-01-08T12:00:00Z">
        <meta property="article:modified_time" content="2026-03-08"></head>
        <body><meta property="article:published_time" content="2020-01-01"><p>As of today</p></body>'''
        result=pages.read_response(Response(raw),self.urls[0])
        self.assertEqual(result['source_dates'],{'modified':['2026-01-08T12:00:00Z','2026-03-08']})
        self.assertEqual(pages.read_response(Response(b'2025-01-01','text/plain'),self.urls[0])['source_dates'],{})
