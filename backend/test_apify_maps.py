import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import httpx
from database import Base, Lead, ScrapeJob, get_db
from routers import scraper
from scrapers import apify_maps as api


class MapsTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool,
                               connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        app = FastAPI()
        app.include_router(scraper.router)
        def session():
            with self.sessions() as db:
                yield db
        app.dependency_overrides[get_db] = session
        self.client = TestClient(app)
        self.enterContext(patch.object(api, "SessionLocal", self.sessions))
        self.enterContext(patch.object(api, "credentials", return_value=("test", None)))
        self.enterContext(patch.object(api.time, "sleep"))
        crawl = {'status':'completed','pages':[], 'emails':['info@example.org'],'phones':[], 'people':[]}
        async def fake_enrich(lead, db, website_crawler=None, **_kwargs):
            result = crawl
            from scrapers.site_crawler import apply_crawl
            apply_crawl(lead, result)
            lead.research_status = 'completed'
            lead.qualification_status = 'qualified'
            lead.status = 'new'
            db.commit()
        self.enterContext(patch.object(api, 'crawl_website', return_value=crawl))
        self.enterContext(patch.object(api, 'enrich_lead', new=fake_enrich))
        self.http = self.enterContext(patch.object(httpx, "request"))

    def start(self):
        return self.client.post("/api/scrape/start", json=dict(provider="apify",allow_paid=True,max_charge_usd=0.50, city="Manchester",
            category="courier", country="UK", max_results=3))

    def test_import(self):
        item = dict(title="Test courier", address="A", phone="01614960000", website="https://example.org")
        self.http.side_effect = [httpx.Response(201, json={"data":{"id":"testRun"}}),
            httpx.Response(503), httpx.Response(200, json={"data":{"status":"SUCCEEDED","defaultDatasetId":"testData"}}),
            httpx.Response(200, json=[item,item,dict(item,address="B")])]
        response = self.start()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.http.call_args_list[0].kwargs["params"]["maxTotalChargeUsd"],0.50)
        self.assertEqual([c.args[0] for c in self.http.call_args_list],["POST","GET","GET","GET"])
        with self.sessions() as db:
            job = db.query(ScrapeJob).one()
            self.assertEqual((job.status, job.leads_found, job.leads_scraped), ("completed",2,3))
            self.assertEqual(db.query(Lead).filter_by(scrape_job_id=job.id,phone="01614960000").count(),2)

    def test_blocked_start(self):
        self.http.side_effect = [httpx.ConnectError("WinError 10061"),
            httpx.Response(403, text="Monthly usage hard limit exceeded")]
        self.assertIn("10061", self.start().text)
        self.assertIn("usage limit", self.start().text)
        with self.sessions() as db:
            self.assertEqual(db.query(ScrapeJob).count(),0)
