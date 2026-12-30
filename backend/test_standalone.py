import asyncio
import json
import unittest
import uuid
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch, AsyncMock, MagicMock
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from database import Base,Lead,ScrapeJob
from scrapers import site_crawler as crawler
from scrapers import google_maps as maps
from routers import scraper


class CrawlTest(unittest.IsolatedAsyncioTestCase):
    async def test_discovered_contact_links_and_structured_people(self):
        requests=[]
        def respond(request):
            requests.append(request.url.path)
            if request.url.path=='/':
                return httpx.Response(200,headers={'content-type':'text/html'},text='<title>Courier</title><a href="/company/get-in-touch">Contact</a><a href="https://other.org/team">Team elsewhere</a>')
            if request.url.path=='/company/get-in-touch':
                return httpx.Response(200,headers={'content-type':'text/html'},text='<a href="mailto:hello@courier.org">Email</a><a href="tel:+441414040001">Call</a><script type="application/ld+json">{"@type":"Person","name":"Jane Example","jobTitle":"Managing Director"}</script><form><input></form>')
            return httpx.Response(404)
        client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.object(crawler,'public_url',new=AsyncMock()),patch.object(crawler.httpx,'AsyncClient',return_value=client):
            result=await crawler.crawl_website('https://courier.org')
        self.assertIn('/company/get-in-touch',requests)
        self.assertEqual(result['emails'],['hello@courier.org'])
        self.assertEqual(result['people'][0]['name'],'Jane Example')
        lead=Lead(business_name='Test',country='UK')
        crawler.apply_crawl(lead,result)
        self.assertEqual(lead.phone,'01414040001')
        self.assertEqual(lead.decision_maker_name,'Jane Example')
        self.assertIsNone(lead.decision_maker_email)
        self.assertTrue(lead.has_contact_form)
        self.assertIn('/company/get-in-touch',lead.source_urls)

    async def test_refused_network_is_recorded_not_raised(self):
        def respond(req): raise httpx.ConnectError('refused')
        client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.object(crawler,'public_url',new=AsyncMock()),patch.object(crawler.httpx,'AsyncClient',return_value=client):
            result=await crawler.crawl_website('https://courier.org')
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['errors'][0]['error'],'ConnectError')

    async def test_private_network_and_redirect_rejected(self):
        with self.assertRaises(ValueError): await crawler.public_url('http://127.0.0.1/private')
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(302,headers={'location':'http://127.0.0.1/private'})))
        check=AsyncMock(side_effect=[None,ValueError('private')])
        with patch.object(crawler,'public_url',check),patch.object(crawler.httpx,'AsyncClient',return_value=client):
            result=await crawler.crawl_website('https://courier.org')
        self.assertEqual(result['status'],'failed')
        self.assertEqual(check.await_count,2)

    async def test_timeout_has_bounded_result(self):
        async def slow(req): await asyncio.sleep(1); return httpx.Response(200)
        client=httpx.AsyncClient(transport=httpx.MockTransport(slow))
        with patch.object(crawler,'public_url',new=AsyncMock()),patch.object(crawler.httpx,'AsyncClient',return_value=client):
            result=await crawler.crawl_website('https://courier.org',budget=.02)
        self.assertEqual(result['errors'][-1]['error'],'Crawl time budget reached')


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)

    def test_branches_with_shared_email_survive_and_existing_contacts_not_overwritten(self):
        with self.sessions() as db:
            data=dict(business_name='Branch',city='Glasgow',email='team@example.org',address='A',phone='01414040001')
            a,new=maps._save_lead(db,data)
            self.assertTrue(new)
            b,new=maps._save_lead(db,dict(data,address='B'))
            self.assertTrue(new)
            a,new=maps._save_lead(db,data)
            self.assertFalse(new)
            crawler.apply_crawl(a,dict(status='completed',pages=[],emails=['other@example.org'],phones=[],people=[]))
            self.assertEqual(a.email,'team@example.org')
            self.assertEqual(db.query(Lead).count(),2)

    def test_cancellation_seen_across_sessions(self):
        with self.sessions() as db:
            job=ScrapeJob(status='running');db.add(job);db.commit()
            with self.sessions() as second:
                other=second.get(ScrapeJob,job.id);other.status='cancelled';second.commit()
            self.assertFalse(asyncio.run(maps._job_allows_work(db,job.id)))

    def test_recovery_reuses_apify_run_without_billed_launch(self):
        with self.sessions() as db:
            db.add(ScrapeJob(status='running',task_payload=json.dumps(dict(provider='apify',run_id='existing-run',limit=3))))
            db.add(ScrapeJob(status='paused',query='couriers',city='Glasgow',category='courier',country='UK',task_payload=json.dumps(dict(provider='local',limit=2))))
            db.commit()
        with patch.object(scraper,'SessionLocal',self.sessions),patch.object(scraper.threading,'Thread') as thread,patch.object(scraper.apify_maps,'credentials',return_value=('test',None)),patch.object(scraper.apify_maps,'launch') as launch:
            scraper.recover_jobs()
        self.assertEqual(thread.call_count,2)
        self.assertEqual(thread.call_args_list[0].kwargs['args'][2],'existing-run')
        launch.assert_not_called()

    def test_migration_is_repeatable_and_preserves_leads(self):
        import migrate
        path=Path(__file__).resolve().parent/('migration-test-'+uuid.uuid4().hex+'.db')
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        with closing(sqlite3.connect(str(path))) as db:
            db.executescript("CREATE TABLE leads (id INTEGER PRIMARY KEY, business_name TEXT); INSERT INTO leads VALUES (1,'Keep me'); CREATE TABLE scrape_jobs (id INTEGER PRIMARY KEY); CREATE TABLE outreach_logs (id INTEGER PRIMARY KEY);")
        with patch.object(migrate,'DB_PATH',str(path)):
            migrate.run_migrations();migrate.run_migrations()
        with closing(sqlite3.connect(str(path))) as db:
            self.assertEqual(db.execute('SELECT business_name FROM leads WHERE id=1').fetchone()[0],'Keep me')
            self.assertIn('website_data',[r[1] for r in db.execute('PRAGMA table_info(leads)')])
            self.assertIn('task_payload',[r[1] for r in db.execute('PRAGMA table_info(scrape_jobs)')])

    def test_crawl_api_persists_contacts_and_evidence(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from database import get_db
        from routers import leads
        app=FastAPI();app.include_router(leads.router)
        def session():
            with self.sessions() as db: yield db
        app.dependency_overrides[get_db]=session
        with self.sessions() as db:
            lead=Lead(business_name='Courier',website='https://courier.org');db.add(lead);db.commit();lid=lead.id
        result=dict(status='completed',pages=[],emails=['hello@courier.org'],phones=[],people=[],socials=[],errors=[])
        from scrapers import providers
        with patch.object(providers,'crawl_with_fallback',new=AsyncMock(return_value=result)),TestClient(app) as client:
            response=client.post(f'/api/leads/{lid}/crawl-website')
        self.assertEqual(response.status_code,200)
        with self.sessions() as db:
            lead=db.get(Lead,lid)
            self.assertEqual(lead.email,'hello@courier.org')
            self.assertEqual(json.loads(lead.website_data)['status'],'completed')


class MapsFlowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(maps,'SessionLocal',self.sessions))
        self.enterContext(patch.object(maps.asyncio,'sleep',new=AsyncMock()))
        with self.sessions() as db:
            job=ScrapeJob(query='courier Glasgow',city='Glasgow',category='courier',country='UK',status='pending')
            db.add(job);db.commit();self.job_id=job.id

    async def run_flow(self, urls, website_status='completed'):
        feed=MagicMock()
        feed.count=AsyncMock(return_value=1)
        feed.evaluate=AsyncMock()
        feed.evaluate_all=AsyncMock(return_value=urls)
        feed.first=feed
        button=MagicMock();button.first=button;button.is_visible=AsyncMock(return_value=False)
        page=MagicMock();page.url='https://www.google.com/maps/search/courier/'
        page.goto=AsyncMock();page.wait_for_selector=AsyncMock()
        page.get_by_role.return_value=button;page.locator.return_value=feed
        detail=MagicMock();detail.goto=AsyncMock();detail.wait_for_selector=AsyncMock()
        context=MagicMock();context.new_page=AsyncMock(side_effect=[page,detail])
        browser=MagicMock();browser.new_context=AsyncMock(return_value=context);browser.close=AsyncMock()
        pw=MagicMock();pw.chromium.launch=AsyncMock(return_value=browser)
        manager=MagicMock();manager.__aenter__=AsyncMock(return_value=pw);manager.__aexit__=AsyncMock(return_value=False)
        data=dict(business_name='Fixture courier',website='https://courier.org',phone=None,city='Glasgow',country='UK',address='A',maps_url='https://www.google.com/maps/place/fixture')
        crawl=dict(status=website_status,pages=[],emails=['info@courier.org'] if website_status=='completed' else [],phones=[],people=[])
        async def fake_enrich(lead, db, website_crawler=None, **_kwargs):
            result = await website_crawler(lead.website) if lead.website and website_crawler else crawl
            from scrapers.site_crawler import apply_crawl
            apply_crawl(lead, result)
            lead.research_status = 'completed'
            lead.qualification_status = 'qualified'
            lead.status = 'new'
            db.commit()
        with patch.object(maps,'async_playwright',return_value=manager),patch.object(maps,'_extract_business_details',new=AsyncMock(return_value=data)),patch.object(maps,'crawl_website',new=AsyncMock(return_value=crawl)),patch.object(maps,'enrich_lead',new=fake_enrich):
            await maps.scrape_google_maps('courier Glasgow','Glasgow','courier','UK',self.job_id,2)
        return feed

    async def test_maps_to_database_to_website_without_phone(self):
        await self.run_flow(['https://www.google.com/maps/place/fixture'])
        with self.sessions() as db:
            job=db.get(ScrapeJob,self.job_id);lead=db.query(Lead).one()
            self.assertEqual(job.status,'completed')
            self.assertEqual(lead.email,'info@courier.org')
            self.assertEqual(lead.crawl_status,'completed')

    async def test_empty_feed_terminates(self):
        feed=await self.run_flow([])
        self.assertLessEqual(feed.evaluate_all.await_count,5)
        with self.sessions() as db:
            self.assertEqual(db.get(ScrapeJob,self.job_id).status,'failed')
            self.assertEqual(db.query(Lead).count(),0)

    async def test_website_failure_does_not_lose_map_listing(self):
        await self.run_flow(['https://www.google.com/maps/place/fixture'],'failed')
        with self.sessions() as db:
            self.assertEqual(db.get(ScrapeJob,self.job_id).status,'completed')
            self.assertEqual(db.query(Lead).one().crawl_status,'failed')


if __name__=='__main__': unittest.main()
