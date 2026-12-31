"""V5 offline acceptance: profiles, evidence, directory entry point and cache."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,patch
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from database import Base,Lead,ScrapeJob,get_db
from research.niche_profiles import all_profiles,get_profile,tracker_profiles
from research.qualification import assess,niche_match,phone,tracker_exclusions,exclusion_keys
from research.directory_research import parse_directory_page,apply_directory_contacts,allowed_source,lookup_directory_contacts,discover_directory_candidates
from research.research_cache import ResearchCache
from research.local_model import validate_candidate
from routers import research,scraper
from test_qualification_v2 import fixture

SOURCE=get_profile('Real Estate')['sources'][0]
URL='https://www.propertymark.co.uk/company/example-estate-agents.html'
HTML="""<html><head><title>Example Estate Agents</title></head><body>
<h1>Example Estate Agents</h1><a href="https://example-estate.test/">Website</a>
<div class="team-card"><h2>Alex Sample</h2><p>Managing Director</p>
<a href="mailto:alex@example-estate.test">Email</a><p>Direct work mobile: 07700 900123</p></div>
<footer>Main office: 01904 496000</footer></body></html>"""
class Profiles(unittest.TestCase):
    def test_current_tabs_and_new_trades(self):
        tabs=['Instructions','Live Dashboard','Real Estate','Ecommerce','Roofing ','Healthcare','Logistics ','Digital Marketing Agencies','IT & Software','Interior Design ','Recruitment Agencies','Sales and Marketing','Finance ','Austarlia ','Bricklaying']
        profiles=tracker_profiles(tabs);names={p['name'] for p in profiles}
        self.assertTrue({'Real Estate','Ecommerce','Roofing','Healthcare','Logistics','Digital Marketing Agencies','IT & Software','Interior Design','Recruitment Agencies','Sales and Marketing','Finance','Australia','Bricklaying'}<=names)
        self.assertFalse(get_profile('Austarlia ').get('enabled',True))
        self.assertEqual(get_profile('online retailers')['phone_policy'],'one_attributed')
        self.assertEqual(get_profile('bricklaying')['phone_policy'],'dual')
        self.assertTrue(niche_match('plumbing contractors','We are plumbers in York'))
        self.assertFalse(niche_match('roofing contractors','Roofing materials supplier. Buy roofing materials','Roofing supply store'))
        self.assertTrue(niche_match('Electrical','Electrical installation and rewiring'))
        self.assertFalse(niche_match('Electrical','Electrical installations','Electrical supplier'))
        self.assertEqual(phone('0123456789','UK'),'')
    def test_ecommerce_phone_exception_never_relaxes_named_evidence(self):
        lead,_,checks=fixture();lead.category='Ecommerce'
        checks['fit']['requested_category']='Ecommerce'
        lead.phone=None;checks['contact_evidence'].pop('business_phone')
        from research.contact_v6 import contact_assess
        self.assertEqual(assess(lead,checks)['status'],'needs_review')
        self.assertEqual(contact_assess(lead,checks)['status'],'contact_qualified')
        lead.decision_maker_phone=None
        self.assertEqual(assess(lead,checks)['status'],'needs_review')
        lead.decision_maker_phone='07700900123'
        lead.decision_maker_email=None
        self.assertEqual(assess(lead,checks)['status'],'needs_review')
    def test_individual_profile_buttons_are_person_attributed(self):
        from scrapers.site_crawler import parse_page
        html="""<html><body><header>Main office: 01904 496000</header><section><h1>Liz Example</h1><p>Managing Director</p></section><aside><a aria-label="Email Liz" href="mailto:liz@example-estate.test">Mail</a><a aria-label="Call Liz" href="tel:07700900125">Phone</a><a aria-label="Call Reception" href="tel:01904496000">Office</a></aside></body></html>"""
        data=parse_page(html,'https://example-estate.test/team/liz-example.html')
        pe=next(p for p in data['people'] if p.get('work_phone'))
        self.assertEqual(pe['name'],'Liz Example');self.assertEqual(pe['email'],'liz@example-estate.test');self.assertEqual(pe['work_phone'],'07700900125')
    def test_snapshot_hashes_contacts_without_pii(self):
        keys,count=tracker_exclusions([['Company Name','Company Website','Business Phone','Business Email','Decision-maker Phone','Decision-maker Email'],['Example Estate Agents','example-estate.test','01904496000','info@example-estate.test','07700900123','alex@example-estate.test']])
        self.assertEqual(count,1)
        self.assertEqual(len(keys),6)
        self.assertTrue(all(len(x)==64 for x in keys))
        self.assertTrue(exclusion_keys('Example Estate Agents','example-estate.test','01904496000',business_email='info@example-estate.test',decision_email='alex@example-estate.test',decision_phone='07700900123')<=keys)

class Directory(unittest.IsolatedAsyncioTestCase):
    async def test_matched_source_and_named_card(self):
        parsed=parse_directory_page(HTML,URL,SOURCE,'Example Estate Agents','https://example-estate.test')
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['people'][0]['work_phone'],'07700900123')
        lead,_,checks=fixture()
        lead.decision_maker_phone=None;checks['contact_evidence'].pop('decision_maker_phone')
        sr=AsyncMock(return_value={'results':[{'url':URL,'title':'Example Estate Agents','snippet':'Example Estate Agents'}]})
        fetch=AsyncMock(return_value={'html':HTML,'url':URL})
        result=await lookup_directory_contacts(lead,'Real Estate',sr,fetch)
        self.assertEqual(result['status'],'matched')
        changed=apply_directory_contacts(lead,checks,result)
        self.assertIn('decision_maker_phone',changed)
        self.assertEqual(lead.decision_maker_phone,'07700900123')
        self.assertEqual(checks['contact_evidence']['decision_maker_phone']['source_url'],URL)
        self.assertEqual(assess(lead,checks)['status'],'qualified')
    async def test_wrong_business_or_source_fails(self):
        self.assertFalse(allowed_source('https://public.example/contacts',SOURCE))
        self.assertFalse(allowed_source('https://www.propertymark.co.uk/login',SOURCE))
        self.assertIsNone(parse_directory_page(HTML,URL,SOURCE,'Other Company','https://example-estate.test'))
        self.assertIsNone(parse_directory_page(HTML,URL,SOURCE,'Example Estate Agents','https://other.example'))
        self.assertIsNone(parse_directory_page(HTML+'<input type="password">',URL,SOURCE,'Example Estate Agents','https://example-estate.test'))
        # Never accept an unscoped multi-company directory or snippets.
        sr=AsyncMock(return_value={'results':[{'url':URL,'title':'Wrong Company','snippet':'Wrong Company'}]})
        fetch=AsyncMock()
        lead,_,_=fixture();r=await lookup_directory_contacts(lead,'Real Estate',sr,fetch)
        self.assertEqual(r['status'],'no_contact_evidence');fetch.assert_not_called()
    async def test_contact_first_preview_candidate_never_qualified(self):
        sr=AsyncMock(return_value={'results':[{'url':URL,'title':'Example Estate Agents','snippet':'Example Estate Agents'}]})
        fetch=AsyncMock(return_value={'html':HTML,'url':URL})
        result=await discover_directory_candidates('Real Estate','York',sr,fetch,limit=3)
        self.assertEqual(len(result['records']),1)
        self.assertFalse(result['paid'])
        self.assertNotIn('qualification_status',result['records'][0])

class CacheAndModel(unittest.IsolatedAsyncioTestCase):
    async def test_bounded_cache_copies_results_and_does_not_cache_failed(self):
        cache=ResearchCache(max_items=2,ttl=15);op=AsyncMock(return_value={'results':[1]})
        a=await cache.get('search','one',op);a['results'].append(2)
        b=await cache.get('search','one',op)
        self.assertEqual(b,{'results':[1]});self.assertEqual(op.await_count,1)
        fail=AsyncMock(return_value={})
        await cache.get('search','fail',fail);await cache.get('search','fail',fail)
        self.assertEqual(fail.await_count,2)
        await cache.get('search','two',op);await cache.get('search','three',op)
        self.assertEqual(cache.stats()['entries'],2)
    async def test_model_requires_exact_evidence_and_rejects_fabrication(self):
        page={'url':'https://example-estate.test/team','text':'Alex Sample Managing Director alex@example-estate.test Direct work mobile: 07700 900123','business_phones':['01904496000']}
        answer={'name':'Alex Sample','title':'Managing Director','email':'alex@example-estate.test','work_phone':'07700900123','excerpt':page['text']}
        valid=validate_candidate(answer,page,'example-estate.test','Alex Sample')
        self.assertIsNotNone(valid);self.assertEqual(valid['email'],'alex@example-estate.test');self.assertEqual(valid['work_phone'],'07700900123')
        self.assertIsNone(validate_candidate({**answer,'excerpt':page['text']+' made up'},page,'example-estate.test','Alex Sample'))
        self.assertIsNone(validate_candidate({**answer,'name':'Robin Example'},page,'example-estate.test','Alex Sample'))
        wrong=validate_candidate({**answer,'work_phone':'07700900124'},page,'example-estate.test','Alex Sample')
        self.assertEqual(wrong['work_phone'],'')

class Endpoints(unittest.TestCase):
    def test_profile_snapshot_and_versioned_queue(self):
        eng=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(eng);sessions=sessionmaker(bind=eng)
        app=FastAPI();app.include_router(research.router);app.include_router(scraper.router)
        def dep():
            with sessions() as db:yield db
        app.dependency_overrides[get_db]=dep
        try:
            with sessions() as db:
                db.add(Lead(business_name='Old checked',research_status='completed',qualification_status='needs_review',research_checks=json.dumps({'existing_qualification_checked':True,'qualification':{'version':2}})));db.commit()
            def fake(ids,target,progress):
                self.assertEqual(len(ids),1);progress('review')
            with patch.object(research,'process_existing_leads',side_effect=fake),patch.object(research,'_existing_runs',{}),TestClient(app) as client:
                r=client.get('/api/research/niches');self.assertEqual(r.status_code,200)
                self.assertEqual(r.json()['tracker_snapshot']['mode'],'not_imported')
                csv=b'Company Name,Company Website,Business Phone,Business Email,Decision-maker Phone,Decision-maker Email\nExample Estate Agents,example-estate.test,01904496000,info@example-estate.test,07700900123,alex@example-estate.test\n'
                imp=client.post('/api/research/tracker-exclusions',files={'file':('tracker.csv',csv,'text/csv')})
                self.assertEqual(imp.status_code,200,imp.text);self.assertEqual(imp.json()['exclusion_keys'],6)
                self.assertIn('imported_at',client.get('/api/research/niches').json()['tracker_snapshot'])
                self.assertEqual(client.post('/api/research/qualify-existing',json={}).status_code,200)
                unsupported=client.post('/api/scrape/start',json={'provider':'contact_first','category':'Bricklaying','city':'UK','country':'UK','max_results':3})
                self.assertEqual(unsupported.status_code,400)
        finally:eng.dispose()

if __name__=='__main__':unittest.main()
