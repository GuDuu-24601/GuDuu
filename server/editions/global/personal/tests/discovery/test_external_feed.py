# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from guduu_personal.discovery import external_feed as feed

class FeedTests(unittest.TestCase):
    def test_rss_plain_text_safe_links_dedup(self):
        raw=b'<rss><channel><item><title>&lt;b&gt;News&lt;/b&gt;</title><description>&lt;script&gt;bad&lt;/script&gt;Summary</description><link>https://example.com/story</link><pubDate>Sun, 29 Nov 2026 10:00:00 GMT</pubDate></item><item><title>Duplicate</title><link>https://example.com/story</link></item><item><title>Unsafe</title><link>javascript:alert(1)</link></item></channel></rss>'
        rows=feed.parse(feed.SOURCES[0],raw)
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['title'],'Duplicate')
        self.assertEqual(feed.plain('<script>bad</script><p>Good &amp; clear</p>'),'Good & clear')
    def test_xml_entities_and_unsafe_links(self):
        with self.assertRaises(ValueError):feed.parse(feed.SOURCES[0],b'<!DOCTYPE x><rss/>')
        for u in ['http://example.com','javascript:hi','https://localhost/a','https://127.0.0.1','https://[::1]/','https://user:pw@example.com','https://example.com:8443/a']:
            self.assertEqual(feed.safe_url(u),'')
    def test_mastodon_public_only(self):
        item=dict(visibility='public',content='<p>A public update</p>',url='https://mastodon.social/@a/1',created_at='2026-11-29T10:00:00Z',account={'display_name':'Alice'})
        values=[item,item|{'visibility':'private'},item|{'sensitive':True},item|{'spoiler_text':'CW'},item|{'reblog':item}]
        rows=feed.parse(feed.SOURCES[3],json.dumps(values).encode())
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['author'],'Alice');self.assertEqual(rows[0]['title'],'A public update')
    def test_cache_partial_failure_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            calls=[]
            def fetch(s):calls.append(s[0]);return [feed.story(s,'Title','Summary','https://example.com/'+s[0],100)]
            first=feed.aggregate(Path(d),fetch,10000)
            self.assertEqual(len(first['items']),len(feed.SOURCES));self.assertEqual(len(calls),len(feed.SOURCES))
            feed.aggregate(Path(d),fetch,10001);self.assertEqual(len(calls),len(feed.SOURCES))
            def broken(s):raise ValueError('no')
            stale=feed.aggregate(Path(d),broken,11000)
            self.assertEqual(len(stale['items']),len(feed.SOURCES)-1);self.assertTrue(all(s['status']=='stale' for s in stale['sources'] if s['id']!='x-public'))
            gone=feed.aggregate(Path(d),broken,100000)
            self.assertEqual(gone['items'],[]);self.assertTrue(all(s['status']=='unavailable' for s in gone['sources']))
    def test_empty_success_and_failure_are_distinct(self):
        with tempfile.TemporaryDirectory() as d:
            def fetch(s):
                if s[0]=='bbc-world':return []
                raise ValueError('down')
            value=feed.aggregate(Path(d),fetch,1000)
            self.assertEqual(value['items'],[]);self.assertEqual(value['sources'][0]['status'],'ready');self.assertEqual(value['sources'][1]['status'],'unavailable')
    def test_auth_checked_before_and_after_and_no_user_query(self):
        class Rejected(Exception):pass
        app=SimpleNamespace(Rejected=Rejected,ROOT=Path('/unused'),identify=lambda:'other')
        with self.assertRaises(Rejected):feed.handle(app,'owner',dict(action='external_feed',revision=''))
        with self.assertRaises(Rejected):feed.handle(app,'owner',dict(action='external_feed',revision='',query='private'))
        original=feed.aggregate; calls=[]
        try:
            app.identify=lambda:'owner' if not calls else 'other'
            def aggregate(root):calls.append(root);return {}
            feed.aggregate=aggregate
            with self.assertRaises(Rejected):feed.handle(app,'owner',dict(action='external_feed',revision=''))
        finally:feed.aggregate=original
    def test_social_headline_does_not_split_word(self):
        content='A ' * 52 + 'celebration ending tomorrow'
        item=dict(visibility='public',content=content,url='https://mastodon.social/@a/1',created_at=None)
        row=feed.parse(feed.SOURCES[3],json.dumps([item]).encode())[0]
        self.assertEqual(row['title']+' '+row['summary'],content.strip())
        self.assertEqual(row['format'],3)
    def test_media_rss_and_social_are_bounded_safe_and_preserve_alt(self):
        raw=b'<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><item><title>Image news</title><link>https://example.com/story</link><media:thumbnail url="https://images.example.com/a.jpg"/><enclosure type="image/jpeg" url="https://127.0.0.1/a"/><media:content medium="image" url="https://images.example.com/a.jpg"/></item></channel></rss>'
        row=feed.parse(feed.SOURCES[0],raw)[0]
        self.assertEqual(row['images'],[dict(url='https://images.example.com/a.jpg',alt='')])
        value=dict(visibility='public',content='Photo update',url='https://mastodon.social/@a/1',media_attachments=[dict(type='image',preview_url='https://images.example.com/a.jpg',description='A &amp; B'),dict(type='video',preview_url='https://images.example.com/video.jpg')])
        self.assertEqual(feed.parse(feed.SOURCES[3],json.dumps([value]).encode())[0]['images'][0]['alt'],'A & B')
        self.assertEqual(len(feed.images([dict(url='https://images.example.com/'+str(i)) for i in range(20)])),4)

    def test_public_youtube_validates_channel_id_and_video_links(self):
        source=next(s for s in feed.SOURCES if s[0]=='youtube-google')
        raw=b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:m="http://search.yahoo.com/mrss/"><yt:channelId>UC_x5XG1OV2P6uZZ5FSM9Ttw</yt:channelId><entry><yt:videoId>abcdefghijk</yt:videoId><title>AI update</title><published>2026-11-30T00:00:00Z</published><author><name>Google</name></author><m:group><m:description>A video</m:description></m:group></entry></feed>'
        item=feed.parse(source,raw)[0]
        self.assertEqual(item['url'],'https://www.youtube.com/watch?v=abcdefghijk')
        self.assertEqual(item['kind'],'video')
        self.assertEqual(item['source_id'],'youtube-google')
        self.assertEqual(item['author'],'Google')
        self.assertEqual(len(feed.parse(source,raw.replace(b'UC_x5XG1OV2P6uZZ5FSM9Ttw',b'_x5XG1OV2P6uZZ5FSM9Ttw'))),1)
        self.assertEqual(feed.parse(source,raw.replace(b'abcdefghijk',b'../../evil')),[])
        with self.assertRaises(ValueError):feed.parse(source,raw.replace(b'UC_x5XG1OV2P6uZZ5FSM9Ttw',b'other'))
        with self.assertRaises(ValueError):feed.parse(source,b'<rss/>')

    def test_x_public_schema_and_link_allowlist(self):
        source=next(s for s in feed.SOURCES if s[0]=='x-public')
        item=dict(title='Official public update',summary='Details',url='https://x.com/NASA/status/123',published=1234,author='NASA',language='en')
        rows=feed.parse(source,json.dumps({'items':[item],'checked_at':1234}).encode())
        self.assertEqual(rows[0]['source_id'],'x-public')
        self.assertEqual(rows[0]['language'],'en')
        self.assertEqual(feed.parse(source,json.dumps({'items':[dict(item,url='https://evil.test/123')],'checked_at':1234}).encode()),[])

    def test_timestamp_fallback_and_bounds(self):
        self.assertIsNone(feed.stamp('invalid'));self.assertEqual(len(feed.plain('x'*1000)),220)
        self.assertEqual(feed.stamp('2026-11-29T10:00:00Z'),feed.stamp('Sun, 29 Nov 2026 10:00:00 GMT'))

if __name__=='__main__':unittest.main()
