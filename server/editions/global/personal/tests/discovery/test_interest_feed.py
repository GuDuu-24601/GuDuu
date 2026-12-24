# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from guduu_personal.discovery import interest_feed as f

class InterestFeedTests(unittest.TestCase):
    def test_only_enabled_shared_topics_no_evidence(self):
        account={'personalization':{'personal':[dict(id='a',name='private full sentence',enabled=True,feed=True),dict(id='b',name='disabled',enabled=False,feed=True)],'work':[]},'feed_interest_discovery':{'learned':[dict(tag_id='a',name='private full sentence',queries=['computer animation'],evidence='my private original text')]}}
        self.assertEqual(f.topics(account),['computer animation'])
        url,params=f.request_spec('interest-news',f.topics(account)[0])
        self.assertEqual(url,'https://news.google.com/rss/search');self.assertNotIn('private',str(params))
    def test_sources_safe_urls_and_unknown_dates(self):
        rows=f.parse('interest-news',b'<rss><channel><item><title>A</title><link>https://example.com/a</link></item><item><title>bad</title><link>http://127.0.0.1</link></item></channel></rss>')
        self.assertEqual(len(rows),1);self.assertIsNone(rows[0]['published'])
    def test_scoped_cache_dedup_and_query_invalidation(self):
        with tempfile.TemporaryDirectory() as directory:
            calls=[]
            def fetch(p,q):
                calls.append((p,q));return [dict(url='https://example.com/'+q,title=q)]
            root=Path(directory);a=f.aggregate(root,'one',['animation'],fetcher=fetch,now=100)
            self.assertEqual(len(a['items']),1);self.assertEqual(len(calls),2)
            self.assertEqual(f.aggregate(root,'one',['animation'],fetcher=fetch,now=101),a);self.assertEqual(len(calls),2)
            f.aggregate(root,'two',['animation'],fetcher=fetch,now=101);self.assertEqual(len(calls),4)
            f.aggregate(root,'one',['robotics'],fetcher=fetch,now=101);self.assertEqual(len(calls),6)
            f.aggregate(root,'one',['animation'],providers=(),fetcher=fetch,now=101);self.assertEqual(len(calls),6)
    def test_failure_explicit_not_fake_success(self):
        with tempfile.TemporaryDirectory() as d:
            def fail(*a):raise TimeoutError()
            r=f.aggregate(Path(d),'one',['animation'],fetcher=fail,now=100)
            self.assertEqual(r['status'],'partial');self.assertEqual(r['items'],[])
            self.assertTrue(all(v['status']=='unavailable' for v in r['sources']))
