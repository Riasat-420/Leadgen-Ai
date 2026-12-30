"""Offline acceptance tests for NSOL strict qualification."""
import json
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
from io import BytesIO
from zipfile import ZipFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, Lead, ScrapeJob
from research import pipeline
from research.qualification import assess, contact_evidence, phone, niche_match, geo_match
from scrapers import site_crawler
from scrapers import providers
from routers import scraper

URL='https://example-estate.test/contact'
HTML="""<html><head><title>Example Estate Agents | York</title></head><body>
<h1>Example Estate Agents</h1><p>Independent estate agency, York YO1 7AB United Kingdom</p>
<div class="team-card"><h2>Alex Sample</h2><p>Managing Director</p>
<p>alex@example-estate.test</p><p>Direct work mobile: 07700 900123</p>
<a href="https://www.linkedin.com/in/alex-sample">LinkedIn</a></div>
<div class="team-card"><h2>Robin Example</h2><p>Director</p>
<p>robin@example-estate.test</p><p>Direct work phone: 07700 900124</p></div>
<footer><p>Main office: 01904 496000</p><a href="mailto:info@example-estate.test">Office email</a></footer>
</body></html>"""

def fixture():
    data=site_crawler.parse_page(HTML,URL)
    result={'status':'completed','pages':[{'url':URL,**data}],**{k:data[k] for k in ('emails','phones','people','socials')},'errors':[]}
    lead=Lead(business_name='Example Estate Agents',website='https://example-estate.test',country='UK',city='York',category='estate agents',address='York YO1 7AB')
    site_crawler.apply_crawl(lead,result)
    evidence=contact_evidence(lead,result)
    checks={'website':{'pages':1},'contact_evidence':evidence,'fit':{'identity':True,'niche':True,'geography':True}}
    return lead,result,checks

class StrictContactTests(unittest.TestCase):
    def test_plain_team_card_and_office_are_separate(self):
        lead,result,checks=fixture()
        self.assertEqual(lead.email,'info@example-estate.test')
        self.assertEqual(lead.phone,'01904496000')
        self.assertEqual(lead.decision_maker_name,'Alex Sample')
        self.assertEqual(lead.decision_maker_email,'alex@example-estate.test')
        self.assertEqual(lead.decision_maker_phone,'07700900123')
        self.assertEqual(lead.linkedin_profile,'https://www.linkedin.com/in/alex-sample')
        self.assertEqual(assess(lead,checks)['status'],'qualified')
        self.assertEqual(len(checks['contact_evidence']),6)

    def test_blank_shared_or_misattributed_fields_cannot_pass(self):
        lead,_,checks=fixture()
        for key in ('phone','email','decision_maker_email','decision_maker_phone','decision_maker_name','decision_maker_title'):
            original=getattr(lead,key); setattr(lead,key,None)
            self.assertEqual(assess(lead,checks)['status'],'needs_review',key)
            setattr(lead,key,original)
        lead.decision_maker_phone=lead.phone
        self.assertEqual(assess(lead,checks)['status'],'needs_review')

    def test_wrong_niche_region_and_duplicate(self):
        lead,_,checks=fixture()
        self.assertTrue(niche_match('estate agents',HTML))
        self.assertFalse(niche_match('ecommerce',HTML))
        self.assertTrue(geo_match('UK','York',lead.address,HTML))
        self.assertFalse(geo_match('UK','Manchester',lead.address,HTML))
        checks['duplicate']={'existing_lead_id':1}
        self.assertEqual(assess(lead,checks)['status'],'needs_review')

    def test_uk_phone_zero_and_reject_short(self):
        self.assertEqual(phone('+44 (0)7700 900123','UK'),'07700900123')
        self.assertEqual(phone('7700900123','UK'),'07700900123')
        self.assertEqual(phone('0161','UK'),'')

    def test_tracker_exclusions_use_only_normalized_keys(self):
        from research.qualification import tracker_exclusions, exclusion_keys
        keys,count=tracker_exclusions([['Company Name ','Company Website','Business Phone','Decision-maker Email'],
                                       ['Example Limited','https://www.example.test','+441904496000','person@example.test']])
        self.assertEqual(count,1)
        self.assertTrue(exclusion_keys('Example Ltd','example.test','01904496000') <= keys)
        self.assertTrue(all(len(k)==64 for k in keys))
        self.assertEqual(tracker_exclusions([['Metric','Count'],['Leads',100]]),(set(),0))
        alias,count=tracker_exclusions([['Column 1','Company Website','Business Phone'],['Example Limited','https://www.example.test','+441904496000']])
        self.assertEqual(count,1)
        self.assertTrue(alias<=keys)
        self.assertGreater(len(keys),len(alias))
        self.assertEqual(tracker_exclusions([['Column 1','Count'],['Leads',100]]),(set(),0))

    def test_contact_link_priority(self):
        paths=['/careers','/about','/team','/contact-us','/team/alex-sample']
        self.assertEqual(sorted(paths,key=site_crawler.contact_link_priority),['/contact-us','/team/alex-sample','/team','/about','/careers'])


    def test_duplicate_keeps_contact_quality_but_blocks_fresh_export(self):
        lead,result,checks=fixture()
        checks['duplicate']={'source':'tracker'}
        self.assertEqual(assess(lead,{**checks,'duplicate':None})['status'],'qualified')
        self.assertEqual(assess(lead,checks)['status'],'needs_review')

    def test_website_and_name_alone_fails(self):
        lead=Lead(business_name='Test',decision_maker_name='Alex Sample',decision_maker_title='Director')
        q=pipeline._auto_qualify(lead,{'website':{'pages':1,'status':'completed'},'decision_maker':{'name':'Alex Sample','title':'Director','source_urls':[URL]}},True)
        self.assertEqual(q['status'],'needs_review')

    def test_xlsx_export_qualified_only_and_text_phones(self):
        engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(engine)
        try:
            with sessionmaker(bind=engine)() as db:
                job=ScrapeJob(status='completed',task_payload=json.dumps({'mode':'qualified','limit':100}))
                db.add(job); db.flush()
                lead,_,checks=fixture()
                lead.scrape_job_id=job.id; lead.qualification_status='qualified'; lead.research_status='completed'; lead.research_checks=json.dumps(checks)
                db.add(lead)
                db.add(Lead(business_name='Incomplete',scrape_job_id=job.id,qualification_status='qualified',research_status='completed'))
                db.commit()
                response=scraper.export_job(job.id,db,file_format='xlsx')
                import asyncio
                async def read():
                    return b''.join([chunk async for chunk in response.body_iterator])
                data=asyncio.run(read())
                with ZipFile(BytesIO(data)) as z:
                    xml=z.read('xl/worksheets/sheet1.xml').decode()
                    self.assertIn('07700900123',xml)
                    self.assertIn('01904496000',xml)
                    self.assertNotIn('Incomplete',xml)
                    self.assertIn('t="inlineStr"',xml)
                    self.assertIn('https://example-estate.test/contact',z.read('xl/worksheets/sheet2.xml').decode())
        finally: engine.dispose()

class FreeModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_pipeline_never_uses_configured_paid_providers(self):
        lead,result,_=fixture()
        db=SimpleNamespace(commit=lambda:None)
        async def fake_search(*a): return {'results':[],'provider':'test','errors':[]}
        with patch.object(pipeline,'RESEARCH_GATE_ENABLED',True),patch.object(pipeline,'analyze_lead') as gemini,patch.object(pipeline,'deep_research_lead') as openai,patch.object(pipeline,'_job_signals',new=AsyncMock(return_value=('none',{'results':[]}))):
            out=await pipeline.enrich_lead(lead,db,website_crawler=AsyncMock(return_value=result),public_searcher=fake_search,qualified_mode=True)
            gemini.assert_not_called(); openai.assert_not_called()
        self.assertEqual(out['status'],'completed')
        self.assertEqual(lead.qualification_status,'qualified',out)

    async def test_cloud_firecrawl_not_implicitly_used(self):
        with patch.object(providers,'FIRECRAWL_LOCAL',False),patch.object(providers,'FIRECRAWL_API_KEY','configured'),patch.object(providers,'firecrawl_scrape',new=AsyncMock()) as paid,patch.object(providers,'crawl_website',new=AsyncMock(return_value={'status':'failed'})) as local:
            await providers.crawl_with_fallback('https://example.test')
            paid.assert_not_awaited(); local.assert_awaited_once()
