import unittest,asyncio,json
from unittest.mock import AsyncMock,patch
from collections import Counter
from research.hybrid_v72 import run_actors,supported,fashion_cards
from research import hybrid_v72 as h
from research.contact_v6 import parse_nested
from database import Base,Lead,ScrapeJob
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
class HybridTests(unittest.IsolatedAsyncioTestCase):
    def test_only_supported_uk_campaign(self):
        self.assertTrue(supported('Real Estate','UK','United Kingdom','UK estate agents'))
        self.assertTrue(supported('Ecommerce','UK','UK','fashion clothing'))
        self.assertFalse(supported('Ecommerce','UK','UK','general retail'))
        self.assertFalse(supported('Ecommerce','London','UK','fashion'))
        self.assertFalse(supported('Real Estate','UK','Australia','agency'))
    def test_index_cards_are_company_seeds_not_qualified(self):
        a='<li class="row"><img alt="Rumi logo"><p>Rumi Made in the UK</p><a href="https://rumi.example">Visit website</a></li>'
        self.assertEqual(len(fashion_cards(a+a)),1)
        self.assertEqual(fashion_cards(a)[0]['people'],[])
        self.assertEqual(fashion_cards(a.replace('Made in the UK','Not confirmed')),[])
    async def test_bounded_queue_and_duplicate_key(self):
        active=peak=0;seen=[]
        async def prod():return [{'key':str(i)} for i in range(7)]
        async def process(lane,r):
            nonlocal active,peak
            active+=1;peak=max(peak,active);await asyncio.sleep(.001);seen.append(r['key']);active-=1;return 'qualified'
        d=await run_actors({'agency':prod,'contact':prod},process,workers=3,capacity=2)
        self.assertEqual(len(seen),7);self.assertEqual(d['duplicate_queue'],7);self.assertLessEqual(peak,3)
    async def test_failed_actor_is_not_success(self):
        async def bad():raise RuntimeError('rate limit')
        async def good():return [{'key':'ok'}]
        d=await run_actors({'agency':bad,'contact':good},AsyncMock(return_value='contact_qualified'))
        self.assertEqual(d['error:agency'],1);self.assertEqual(d['outcome:contact_qualified'],1)
    async def test_full_pilot_in_memory_dedup(self):
        eng=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool);Base.metadata.create_all(eng);S=sessionmaker(bind=eng)
        with S() as db:
            job=ScrapeJob(query='[Hybrid] Estate agents in UK',city='UK',country='United Kingdom',category='Real Estate',status='pending',task_payload=json.dumps({'limit':10,'mode':'contact_qualified','provider':'hybrid'}));db.add(job);db.commit();jid=job.id
        sample=parse_nested('<h2>Nested York</h2><h1>The modern estate agent</h1><h2>Get in touch</h2><p>jane.sample@nested.com - 01904 123456</p><p>Jane Sample - Area Partner</p><p>I run my own area and 100% of my pay is based on sales.</p>','https://nested.com/york')
        with patch.object(h,'SessionLocal',S),patch.object(h,'discover_directory_candidates',AsyncMock(return_value={'records':[],'pages_checked':0,'errors':[]})),patch.object(h,'collect',AsyncMock(return_value=([sample,sample],{'source_counts':{'nested':2}}))),patch.object(h,'search',AsyncMock(return_value={'results':[]})),patch.object(h,'enhance',AsyncMock()):
            await h.run_async(jid)
        with S() as db:
            j=db.get(ScrapeJob,jid);self.assertEqual(j.status,'completed',j.error_message);self.assertEqual(j.leads_found,1);self.assertEqual(db.query(Lead).count(),1);self.assertEqual(db.query(Lead).first().qualification_status,'contact_qualified')
