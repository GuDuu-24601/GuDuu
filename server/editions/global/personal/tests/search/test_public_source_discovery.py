# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import Mock,patch
from guduu_personal.search import public_source_discovery as discovery
from guduu_personal.search import public_page_reader as pages
from guduu_personal.search.authorized_read_tools import Reads
from test_public_page_reader import Response


class Discovery(unittest.TestCase):
    def reader(self):
        reader=Reads(None,'fixture','turn','thread',{'text':'Compare official reports'})
        reader.check=Mock()
        reader.save=lambda key,value:reader.results.update({key:value})
        return reader

    def test_only_result_links_nominate_https_sources(self):
        html=b"""<a href="https://not-listed.example">irrelevant</a>
          <a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fofficial.example%2Farticle">Original <b>paper</b></a>
          <a class="result-link" href="https://official.example/article#p">duplicate</a>
          <a class="result-link" href="javascript:void(0)">discard</a>"""
        result=pages.read_response(Response(html),discovery.search_url('public topic'))
        self.assertEqual(result,{'status':'candidates','candidates':[{'title':'Original paper','url':'https://official.example/article'}]})
        self.assertNotIn('paragraphs',result)

    def test_read_authority_is_scoped_to_observed_results_on_current_task(self):
        one,two=self.reader(),self.reader()
        url='https://official.example/report'
        listing={'status':'candidates','candidates':[{'title':'Report','url':url}]}
        page={'source':url,'citation_key':'abc','status':'read','sha256':'abcd','paragraphs':[{'id':'P1','text':'Actual text'}]}
        with patch.object(pages,'read',side_effect=[listing,page]) as wire:
            for _ in range(2):
                self.assertEqual(discovery.discover(one,{'query':'the topic'}),listing)
            for reader,dest in ((two,url),(one,url+'?changed')):
                with self.assertRaisesRegex(ValueError,'url_not_supplied'):
                    reader.public_page({'url':dest})
            ref=discovery.model_listing(one,{'query':'the topic'})['candidates'][0]['source_ref']
            with self.assertRaisesRegex(ValueError,'unknown_source_ref'):
                two.public_page({'source_ref':ref})
            with self.assertRaisesRegex(ValueError,'choose_one'):
                one.public_page({'source_ref':ref,'url':url})
            self.assertNotIn('invented',pages.cite('invented report',one.results))
            self.assertEqual(one.public_page({'source_ref':ref})['paragraphs'],page['paragraphs'])
            self.assertEqual(discovery.report_urls(one.doc['text'],one.results),[url])
            self.assertEqual(wire.call_count,2)

    def test_empty_and_failed_searches_cannot_become_report_evidence(self):
        url=discovery.search_url('unknown topic')
        for resp in (Response(b'No results'),Response(b'login',status=403)):
            result=pages.read_response(resp,url)
            self.assertFalse(result.get('candidates'))
            self.assertFalse(result.get('paragraphs'))
        reader=self.reader()
        with patch.object(pages,'read',return_value={'status':'no_verified_candidates','candidates':[]}) as wire:
            for q in ('one','two'):
                discovery.discover(reader,{'query':q})
            with self.assertRaisesRegex(ValueError,'limit'):
                discovery.discover(reader,{'query':'three'})
            self.assertEqual(wire.call_count,2)

    def test_failed_first_publisher_keeps_second_publishers_slots_on_resume(self):
        reader = self.reader()
        reader.doc['text'] = 'Compare NASA and NOAA'
        result = {'status':'page_unavailable', 'candidates':[]}
        with patch.object(pages, 'read', return_value=result) as wire:
            for provider in ('duckduckgo','bing'):
                discovery.discover(reader, {'query':'NASA original report','provider':provider})
            with self.assertRaisesRegex(ValueError, 'search_limit'):
                discovery.discover(reader, {'query':'NASA again'})
            resumed = self.reader()
            resumed.doc = reader.doc.copy()
            resumed.results.update(reader.results)
            for provider in ('duckduckgo','bing'):
                discovery.discover(resumed, {'query':'NOAA original','publisher':'NOAA','provider':provider})
            discovery.discover(resumed, {'query':'NOAA original','provider':'bing'})
            self.assertEqual(wire.call_count, 4)
            with self.assertRaisesRegex(ValueError,'publisher_must'):
                discovery.discover(resumed, {'query':'third site','publisher':'third'})

    def test_rss_retains_only_public_results_and_skips_empty_queries(self):
        raw=b'<rss><channel><item><link>https://official.example/a</link><title>A</title></item><item><link>https://127.0.0.1/x</link><title>B</title></item></channel></rss>'
        self.assertEqual(discovery.listing(raw,None,'bing')['candidates'],[{'url':'https://official.example/a','title':'A'}])
        self.assertFalse(discovery.listing(b'<!DOCTYPE x>'+raw,None,'bing')['candidates'])
        self.assertIsNone(discovery.provider_for('https://official.example/page?q=+'))
        self.assertEqual(discovery.provider_for(discovery.search_url('public topic','bing')),'bing')

class OriginalEvidence(unittest.TestCase):
    def test_destination_is_observed_and_reviewed_for_each_lookup(self):
        reader=Discovery().reader()
        reader.doc['text']='Compare NASA and NOAA'
        homepage={'url':'https://www.nasa.gov/','title':'NASA'}
        article={'url':'https://www.nasa.gov/news-release/annual-results/','title':'Annual temperatures in 2020'}
        def fetch(actor,turn,url):
            if url.startswith(discovery.NASA_SEARCH+'?'):
                return dict(status='candidates',candidates=[article])
            return dict(status='candidates',candidates=[homepage])
        with patch.object(pages,'read',side_effect=fetch) as wire:
            first=discovery.model_listing(reader,{'query':'NASA 2020 temperatures'})
            self.assertEqual(first['candidates'],[])
            second=discovery.model_listing(reader,{'query':'NASA annual temperatures 2020','provider':'bing'})
            ref=second['candidates'][0]['source_ref']
            self.assertEqual(discovery.resolve_ref(reader,ref),article['url'])
            self.assertEqual(wire.call_count,2)
            self.assertNotIn(homepage['url'],discovery.saved_candidates(reader.results))

    def test_another_publishers_homepage_scopes_next_reviewed_query(self):
        reader=Discovery().reader()
        reader.doc['text']='Compare ACME reports'
        with patch.object(pages,'read',side_effect=[
                {'status':'candidates','candidates':[{'title':'ACME','url':'https://acme.example/'}]},
                {'status':'candidates','candidates':[{'title':'Annual report','url':'https://acme.example/annual'}]}]) as wire:
            self.assertFalse(discovery.model_listing(reader,{'query':'ACME figures'})['candidates'])
            self.assertTrue(discovery.model_listing(reader,{'query':'ACME annual report'})['candidates'])
            self.assertEqual(wire.call_args.args[2],discovery.search_url('site:acme.example ACME annual report'))

    def test_sitemap_limits_candidates_to_observed_agency_articles(self):
        raw=b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>http://www.ncei.noaa.gov/news/global-climate-202012</loc></url><url><loc>https://other.example/news/test</loc></url></urlset>'
        rows=discovery.index_listing(raw,'noaa')['candidates']
        self.assertEqual([r['url'] for r in rows],['https://www.ncei.noaa.gov/news/global-climate-202012'])
        self.assertFalse(discovery.index_listing(b'<!DOCTYPE x>'+raw,'noaa')['candidates'])

    def test_claim_must_match_its_own_original_sentence(self):
        def check(url,statement):
            page=dict(status='read',source=url,sha256='abc',citation_key='key',paragraphs=[
                dict(id='P1',text='Temperatures did not rise in 2020.'),dict(id='P2',text='Temperatures rose in 2021.')])
            return discovery.verified_report_sources(statement,{'page:a':{'payload':page}},'NASA temperature')
        url='https://www.nasa.gov/news-release/test/'
        good='Temperatures did not rise in 2020. [[web:key:P1]]'
        self.assertEqual(check(url,good),[url])
        for bad in ['Temperatures rose in 2020. [[web:key:P1]]',good.replace('P1','P2'),good+'\nAnother unsupported conclusion.', 'rise in 2020. [[web:key:P1]]']:
            self.assertFalse(check(url,bad))
        self.assertFalse(check('https://www.nasa.gov/?m=0',good))

class OrderedResearchActions(unittest.TestCase):
    @staticmethod
    def action(name, **args):
        import json
        return '<guduu_action>'+json.dumps({'tool':name,'arguments':args})+'</guduu_action>'

    def test_resume_second_action_reuses_first_article_and_model_step(self):
        import asyncio
        import copy
        from guduu_personal.execution import agent_loop
        from guduu_personal.billing import task_budget
        from guduu_personal.privacy.privacy_tasks import PrivacyPause
        from test_agent_loop import gateway_check
        text = 'Compare NASA and NOAA annual temperatures'
        url = 'https://www.nasa.gov/news-release/annual-temperature/'
        query = 'NOAA annual temperatures'
        doc = {'text':text,'authorized_read_results':{'discovery:seed':{'publisher':'nasa','payload':
               {'status':'candidates','candidates':[{'url':url,'title':'NASA annual temperatures'}]}}}}
        approved = False
        sent = []
        model_calls = []
        checkpoints = {}

        def fetch(actor,turn,destination):
            self.assertEqual(turn,'original')
            if destination!=url and not approved:
                raise PrivacyPause({'target':destination})
            sent.append(destination)
            if destination==url:
                return dict(source=url,status='read',citation_key='nasa',read_at='fixture',sha256='a'*64,
                            paragraphs=[{'id':'P'+str(n),'text':'NASA observation '+str(n)} for n in range(1,17)])
            return {'status':'candidates','candidates':[{'title':'Annual temperatures','url':'https://www.noaa.gov/news/annual'}]}

        def checkpoint(key,value=None,write=False):
            if write:
                checkpoints[key]=value
            return checkpoints.get(key)

        def run(saved_doc):
            reader=Reads(None,'actor','original','thread',saved_doc)
            reader.check=Mock()
            reader.save=lambda key,value: reader.results.update({key:value})
            read=self.action('public_page_read',source_ref=discovery.source_ref(reader,url),start=11)
            search=self.action('public_source_search',query=query,publisher='NOAA')
            tools=[agent_loop.Tool('public_page_read','Read',{'source_ref':{'description':'reference'},'start':{'description':'offset'}},reader.public_page),
                   agent_loop.Tool('public_source_search','Search',{'query':{'description':'query'},'publisher':{'description':'publisher'}},lambda args:discovery.model_listing(reader,args))]
            async def generate(settings,messages):
                gateway_check(messages)
                model_calls.append(messages)
                if len(messages)==2:
                    return read+'\n'+search,{}
                if 'ORIGINAL_PASSAGES_NEEDED' in messages[-1]['content']:
                    return 'Missing second article',{}
                self.assertEqual([m['content'] for m in messages if m['role']=='assistant'],[read,search])
                self.assertIn('NASA observation 11',messages[-3]['content'])
                self.assertIn('Annual temperatures',messages[-1]['content'])
                # Two discoveries require two reads before the ordinary final check.
                return 'Evidence available',{}
            async def step(messages):
                return await task_budget.cached_generate(generate,{},messages)
            return asyncio.run(agent_loop.run(step,'system',[],text,tools=tools,max_steps=agent_loop.RESEARCH_STEPS))

        with patch.object(pages,'read',side_effect=fetch),patch.object(task_budget,'checkpoint',side_effect=checkpoint):
            with self.assertRaises(PrivacyPause):
                run(doc)
            self.assertEqual(sent,[url])
            approved=True
            # Recreate the reader and loop from persisted turn data.
            answer,_,trace=run(copy.deepcopy(doc))
            self.assertEqual(answer,'Missing second article')
            self.assertEqual(sent,[url,discovery.search_url(query)])
            self.assertEqual(sum(len(m)==2 for m in model_calls),1)
            self.assertEqual([r['tool'] for r in trace[:2]],['public_page_read','public_source_search'])

    def test_mixed_or_over_budget_batch_cannot_start(self):
        from guduu_personal.execution import agent_loop
        read=self.action('public_page_read',start=11)
        tools={'public_page_read':agent_loop.Tool('public_page_read','read',{'start':{'description':'offset'}},lambda _:None)}
        self.assertEqual(agent_loop.research_batch(read+' '+read,tools,2),[read,read])
        for other in (self.action('send_mail'),self.action('public_page_read',start=True),'prose '+read):
            self.assertFalse(agent_loop.research_batch(read+' '+other,tools,2))
        self.assertFalse(agent_loop.research_batch(read+' '+read,tools,1))

    def test_redundant_close_and_reviewed_catalogue_handoff(self):
        import asyncio
        from guduu_personal.execution import agent_loop
        reader = Discovery().reader()
        reader.doc['text'] = 'Compare NASA and NOAA global temperature in 2020'
        global_url = 'https://www.ncei.noaa.gov/news/global-climate-202012'
        national_url = global_url.replace('/global-', '/national-')
        nasa_url = 'https://www.nasa.gov/news-release/annual-temperature/'
        nasa = {'status':'read','sha256':'a'*64,'read_at':'fixture','citation_key':'nasa','source':nasa_url,'paragraphs':[{'id':'P1','text':'NASA retained original'}]}
        reader.results.update({'page:nasa':{'payload':nasa}, 'discovery:first':{'publisher':'noaa','payload':{}}})
        catalogue = {'status':'candidates','source':discovery.NCEI_MAP,'candidates':[
            {'title':'national climate 202012','url':national_url},
            {'title':'global climate 202012','url':global_url}]}
        article = {'status':'read','sha256':'b'*64,'read_at':'fixture','citation_key':'noaa','source':global_url,'paragraphs':[{'id':'P1','text':'NOAA retained original'}]}
        query = 'NOAA global climate 2020 annual'
        command = self.action('public_source_search',query=query)
        async def step(messages):
            if len(messages)==2:
                return command+'\n</guduu_action>', {}
            return 'Finished reading', {}
        tools = [agent_loop.Tool('public_page_read','read',{'source_ref':{'description':'observed reference'}},reader.public_page),
                 agent_loop.Tool('public_source_search','search',{'query':{'description':'query'}},lambda args:discovery.model_listing(reader,args))]
        with patch.object(pages,'read',side_effect=[catalogue,article]) as fetch:
            _,_,trace = asyncio.run(agent_loop.run(step,'system',[],reader.doc['text'],tools=tools,max_steps=agent_loop.RESEARCH_STEPS))
        self.assertEqual([c.args[2] for c in fetch.call_args_list],[discovery.NCEI_MAP,global_url])
        self.assertEqual(trace[:2],[{'tool':name,'status':'ok'} for name in ('public_source_search','public_page_read')])
        self.assertEqual(reader.results['page:nasa']['payload'],nasa)
        self.assertIn(article,[entry['payload'] for entry in reader.results.values()])

    def test_last_catalogue_lookup_reserves_reviewed_read_and_report(self):
        import asyncio
        import json
        from guduu_personal.execution import agent_loop
        from guduu_personal.privacy.privacy_tasks import PrivacyPause
        from test_agent_loop import gateway_check
        reader = Discovery().reader()
        reader.doc['text'] = 'Compare NASA and NOAA global temperature in 2020'
        nasa_url = 'https://www.nasa.gov/news-release/annual/'
        noaa_url = 'https://www.ncei.noaa.gov/news/global-climate-202012'
        def page(url, agency):
            return dict(source=url,status='read',citation_key=agency,sha256=agency,read_at='fixture',
                        paragraphs=[{'id':'P1','text':agency+' observed annual temperatures.'}])
        reader.results['discovery:nasa']={'publisher':'nasa','payload':{'candidates':[{'url':nasa_url,'title':'Annual'}]}}
        reader.results['discovery:noaa']={'publisher':'noaa','payload':{'candidates':[]}}
        approved=False
        wire=[]
        def fetch(actor,turn,url):
            if url==noaa_url and not approved:
                raise PrivacyPause({'target':url})
            wire.append(url)
            if url==discovery.NCEI_MAP:
                return dict(source=url,status='candidates',candidates=[{'title':'global climate 202012','url':noaa_url}])
            return page(url,'nasa' if url==nasa_url else 'noaa')
        tools=[agent_loop.Tool('public_page_read','Read',{'source_ref':{'description':'reference'}},reader.public_page),
               agent_loop.Tool('public_source_search','Search',{'query':{'description':'query'}},lambda args:discovery.model_listing(reader,args))]
        async def step(messages):
            gateway_check(messages)
            used=(len(messages)-2)//2
            if used<4:
                return self.action('public_page_read',source_ref=discovery.source_ref(reader,nasa_url)),{}
            if used<9:
                return '<guduu_action>malformed</guduu_action>',{}
            if used==9:
                return self.action('public_source_search',query='NOAA 2020 global temperature'),{}
            self.assertEqual(len(messages),22)
            self.assertIn('noaa observed annual temperatures.',messages[-1]['content'])
            passages=discovery.report_passages(reader.results,reader.doc['text'])
            return discovery.selected_findings(json.dumps(list(passages)),passages),{}
        def run():
            return asyncio.run(agent_loop.run(step,'system',[],reader.doc['text'],tools=tools,max_steps=agent_loop.RESEARCH_STEPS))
        with patch.object(pages,'read',side_effect=fetch):
            with self.assertRaises(PrivacyPause):
                run()
            self.assertEqual(wire,[nasa_url,discovery.NCEI_MAP])
            approved=True
            answer,usage,trace=run()
        self.assertEqual(wire,[nasa_url,discovery.NCEI_MAP,noaa_url])
        self.assertEqual(len(usage),11)
        self.assertEqual(trace[-1],{'tool':'public_page_read','status':'ok'})
        self.assertEqual(set(discovery.verified_report_sources(answer,reader.results,reader.doc['text'])),{nasa_url,noaa_url})

    def test_catalogue_requires_unambiguous_annual_subject(self):
        reader=Discovery().reader()
        result={'status':'candidates','source':discovery.NCEI_MAP,'candidates':[
            {'url':'https://www.ncei.noaa.gov/news/global-climate-202012','title':'global climate 202012'}]}
        with patch.object(discovery,'discover',return_value=result):
            for question in ('2020 January global temperature','2020 and 2021 global climate','2020年1月全球氣溫','2020 national climate'):
                reader.doc['text']=question
                self.assertNotIn('article_ref',discovery.model_listing(reader,{}))

class SavedReportPassages(unittest.TestCase):
    def test_selection_resumes_from_two_independent_snapshots(self):
        import json
        question='Compare NASA and NOAA measurements and explain the difference.'
        results={}
        for agency in ('nasa','noaa'):
            url='https://www.'+agency+'.gov/news/test'
            results['page:'+agency]={'payload':dict(status='read',source=url,sha256=agency,citation_key=agency,
                paragraphs=[{'id':'P1','text':agency+' measured a different temperature.'}])}
        passages=discovery.report_passages(results,question)
        messages=discovery.selection_messages(question,passages)
        self.assertEqual([m['role'] for m in messages],['system','user'])
        self.assertNotIn('https://',messages[-1]['content'])
        findings=discovery.selected_findings(json.dumps(list(passages)),passages)
        self.assertEqual(discovery.verified_report_sources(findings,results,question),
                         [v['payload']['source'] for v in results.values()])
        for invalid in ('[]','["noaa_a"]','["nasa_a","noaa_z"]','<guduu_action>','{"nasa_a":"invented"}'):
            with self.assertRaises(discovery.InsufficientEvidence):
                discovery.selected_findings(invalid,passages)
        results['page:noaa']['payload']['sha256']='nasa'
        self.assertFalse(discovery.report_passages(results,question))
        del results['page:noaa']
        self.assertFalse(discovery.report_passages(results,question))
