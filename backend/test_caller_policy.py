import csv
from datetime import datetime, timezone
from io import BytesIO, StringIO
import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, CallerDelivery, Lead, ScrapeJob, Setting, get_db
from research import website_batch as batch
from research.caller_policy import decide
from research.contact_v6 import collect, person_keys
from research.safeguards import permitted_url
from routers import callers, research, scraper
from scrapers.site_crawler import parse_page
from test_qualification_v2 import HTML, URL


def parsed(html,url):
    return dict(url=url,**parse_page(html,url))


def store():
    site='https://example.test'
    home=parsed('<title>Example Goods</title><p>York YO1 7AB United Kingdom</p>'
                '<a href="/products/coat">Coat</a><form action="/cart/add"></form>',site)
    about=parsed('<p>Jane Smith (Founder)</p>',site+'/about')
    contact=parsed('<p>General enquiries: 01904 496000</p>',site+'/contact')
    return {'status':'completed','pages':[home,about,contact]}


def estate():
    return {'status':'completed','pages':[parsed(HTML,URL)]}


class Policy(unittest.TestCase):
    def test_verified_office(self):
        lead,c,d=batch.analyse(batch.seed('Example Goods','https://example.test'),'Ecommerce',1,store())
        self.assertEqual(d.tier,'agency_phone',d)
        from research.dashboard_quality import classify
        self.assertTrue(classify(lead,c)['agency_qualified'])
        self.assertFalse(lead.decision_maker_phone)
        self.assertEqual(lead.phone,'01904496000')
        c['direct_search']['completed']=False
        self.assertFalse(decide(lead,c).eligible)

    def test_direct_and_contact(self):
        for extra,tier in [('', 'direct_phone'),('<p>jane.smith@example.test</p>','contact')]:
            result=store()
            result['pages'][1]=parsed('<article><h2>Jane Smith</h2><p>Founder</p>'
                '<p>Direct work mobile 07700 900123</p>'+extra+'</article>','https://example.test/about')
            lead,c,d=batch.analyse(batch.seed('Example Goods','https://example.test'),'Ecommerce',1,result)
            self.assertEqual(d.tier,tier,d)
            c['contact_evidence']['decision_maker_phone']['checked_at']='2000-01-01T00:00:00Z'
            self.assertNotIn('07700900123',decide(lead,c).phones)

    def test_wrong_niche_and_unreachable(self):
        for reason in ('niche','errors','denied'):
            result=store()
            if reason=='niche':
                result['pages'][0]['retail_controls']=False
            elif reason=='errors':
                result['errors']=[{'error':'HTTP_403'}]
            else:
                result['pages'][1]['url']='https://exp.uk.com/team'
            _,_,d=batch.analyse(batch.seed('Example Goods','https://example.test'),'Ecommerce',1,result)
            self.assertFalse(d.eligible,reason)

    def test_held(self):
        lead,c,d=batch.analyse(batch.seed('Example Estate Agents',URL),'Real Estate',1,estate())
        self.assertEqual(d.tier,'full',d)
        for extra in ({'new_export_eligible':False},{'duplicate':True},{'conflicts':['conflict']},
                      {'manual_audit_20261231':{'result':'needs_review'}},{'suppressed':True}):
            self.assertFalse(decide(lead,{**c,**extra}).eligible)
        lead.decision_maker_name='Other Person'
        self.assertFalse(decide(lead,c).eligible)

    def test_limited_numbers(self):
        for label in ('Complaints','Crisis','Emergency','Safeguarding','Privacy','DPO','Applicants only'):
            page=parsed('<p>'+label+' <a href="tel:01904496000">Phone us</a></p>',URL)
            self.assertEqual(page['business_phones'],[],label)

    def test_no_name_only_collapse(self):
        self.assertFalse(person_keys('Jane Smith','js@example.test','07700900123') &
                         person_keys('Jane Smith','js@other.test','07700900124'))

    def test_verification_no_phone_goes_to_review(self):
        from routers.verification import export_sheets
        from types import SimpleNamespace
        record=SimpleNamespace(id=1,state='approved',identity='{}',raw='{}',duplicate_of=None,
                               result=json.dumps({'fields':{'person_name':{'value':'Jane Smith'},'person_role':{'value':'Founder'}}}))
        sheets=dict(export_sheets([record]))
        self.assertEqual(len(sheets['Research only']),1)
        self.assertEqual(len(sheets['Needs review']),2)

    def test_held_hosts(self):
        for url in ('https://exp.uk.com','https://join.exp.uk.com./','https://www.britishmadeclothing.co.uk/brands'):
            self.assertFalse(permitted_url(url))
            with self.assertRaises(ValueError):
                batch.seed('Example',url)


class SourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_linked_product_without_cart_action(self):
        import httpx
        from scrapers import site_crawler as crawler
        seen=[]
        def respond(req):
            seen.append(req.url.path)
            pages={'/robots.txt':'','/':'<a href="/products/coat">Coat</a><a href="/products/hat">Hat</a><a href="/checkout">Checkout</a>',
                   '/products/coat':'<form action="/cart/add"><button>Add to basket</button></form>'}
            return httpx.Response(200,text=pages[req.url.path],headers={'content-type':'text/html'})
        client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.object(crawler,'public_url',AsyncMock()),patch.object(crawler.httpx,'AsyncClient',return_value=client),patch.object(crawler.CACHE,'rate_limit',AsyncMock()):
            result=await crawler.crawl_website('https://example.test/',paced=True,verify_store=True)
        self.assertEqual(seen,['/robots.txt','/','/products/coat'])
        self.assertTrue('Add to basket' in result['pages'][1]['text'])

    async def test_denied_adapters_do_not_fetch(self):
        for active in ([],['exp']):
            reader=AsyncMock()
            reader.pages=reader.errors={}
            await collect('Real Estate','UK','UK',reader=reader,enabled=active)
            reader.read.assert_not_awaited()


class Delivery(unittest.TestCase):
    def setUp(self):
        engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(engine)
        self.Session=sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        app=FastAPI()
        for r in (callers, research, scraper):
            app.include_router(r.router)
        def session():
            with self.Session() as db:
                yield db
        app.dependency_overrides[get_db]=session
        self.client=TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.object(batch,'SessionLocal',self.Session))

    def start(self):
        with patch.object(batch,'crawl_website',AsyncMock(return_value=estate())) as fetch:
            response=self.client.post('/api/callers/start',data=dict(category='Real Estate',limit=2,approved='true'),
                files={'file':('source.csv','Company Name,Company Website\nExample Estate Agents,'+URL+'\nExample Estate Agents,'+URL+'\n')})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(fetch.await_count,1)
        self.id=response.json()['job_id']
        self.root='/api/callers/'+str(self.id)
        report=self.client.get(self.root+'/preview').json()
        self.assertEqual(report['ready_for_screening'],1,report)
        self.assertEqual(report['tiers'],{'full':1})
        status=self.client.get('/api/scrape/status/'+str(self.id)).json()
        self.assertEqual(status['stop_reason'],'input_exhausted')
        self.assertEqual(status['leads_found'],1)
        self.assertEqual(status['duplicate_skipped'],1)
        self.rows=list(csv.reader(StringIO(self.client.get(self.root+'/screening.csv').text)))
        self.assertEqual(len(self.rows),3)
        review=load_workbook(BytesIO(self.client.get(self.root+'/review.xlsx').content))
        self.assertEqual(review.worksheets[0]['A2'].value,self.rows[1][0])
        self.assertEqual(review['Evidence'].max_row,10)
        review.close()
        for row in self.rows[1:]:
            row[2:]=['clear','clear','clear','yes',datetime.now(timezone.utc).isoformat()]

    def tracker(self,number='01904496999'):
        res=self.client.post('/api/research/tracker-exclusions',files={'file':('tracker.csv',
            'Company Name,Business Phone\nOther Firm,'+number+'\n')})
        self.assertEqual(res.status_code,200,res.text)

    def release(self):
        out=StringIO()
        csv.writer(out).writerows(self.rows)
        return self.client.post(self.root+'/release',data={'confirmed':'true'},files={'file':('checks.csv',out.getvalue())})

    def test_release_and_replay(self):
        self.start()
        self.assertEqual(self.release().status_code,409)
        self.tracker()
        self.rows[1][2]='blocked'
        self.assertEqual(self.release().status_code,409)
        self.rows[1][2]='clear'
        for i in range(2):
            res=self.release()
            self.assertEqual(res.status_code,200,res.text if not res.is_success else '')
            book=load_workbook(BytesIO(res.content))
            self.assertEqual(book['Real Estate'].max_row,2)
            self.assertEqual(book['Real Estate']['H2'].value,'07700900123')
            self.assertEqual(book['Real Estate']['D2'].value,'01904496000')
            self.assertEqual(book['Evidence'].max_row,10)
            book.close()
        with self.Session() as db:
            self.assertEqual(db.query(CallerDelivery).count(),6)
        self.tracker('07700900123')
        self.assertEqual(self.release().status_code,409)

    def test_stale_edited_missing_and_duplicate_screening(self):
        self.start()
        self.tracker()
        row=self.rows.pop()
        self.assertEqual(self.release().status_code,409)
        self.rows.extend([row,row])
        self.assertEqual(self.release().status_code,400)
        self.rows.pop()
        row[-1]='2000-01-01T00:00:00Z'
        self.assertEqual(self.release().status_code,409)
        row[-1]=datetime.now(timezone.utc).isoformat()
        with self.Session() as db:
            lead=db.query(Lead).one()
            lead.decision_maker_phone='07700900125'
            db.commit()
        self.assertEqual(self.release().status_code,409)

    def test_stale_tracker(self):
        self.start()
        self.tracker()
        with self.Session() as db:
            meta=db.get(Setting,'tracker_exclusion_metadata_v5')
            data=json.loads(meta.value)
            data['imported_at']='2000-01-01T00:00:00Z'
            meta.value=json.dumps(data)
            db.commit()
        self.assertEqual(self.release().status_code,409)
