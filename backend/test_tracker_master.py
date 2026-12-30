import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from database import Base,Lead,Setting,get_db
from routers import workspace_v6,leads
class TrackerMasterTests(unittest.TestCase):
 def test_master_excludes_future_candidates(self):
  engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False});Base.metadata.create_all(engine);sessions=sessionmaker(bind=engine);self.addCleanup(engine.dispose)
  app=FastAPI();app.include_router(workspace_v6.router);app.include_router(leads.router)
  def session():
   with sessions() as db:yield db
  app.dependency_overrides[get_db]=session
  with sessions() as db:
   db.add(Setting(key='tracker_master_mode',value='true'))
   db.add(Lead(business_name='Master test',category='Real Estate',country='UK',source='google_sheet_import',research_status='pending'))
   db.add(Lead(business_name='Staging test',category='Real Estate',country='UK',source='google_maps',research_status='pending'))
   db.commit()
  client=TestClient(app)
  with patch.object(workspace_v6,'health',return_value={'leadgen':'healthy','firecrawl':'healthy'}):
   result=client.get('/api/research/v6/overview').json()
  self.assertEqual(result['totals']['discovered'],1);self.assertEqual(result['totals']['staging'],1);self.assertTrue(result['master_mode'])
  for scope,n in [('master',1),('staging',1),('all',2)]:
   self.assertEqual(client.get('/api/leads',params={'scope':scope,'research_status':'any'}).json()['total'],n)
  self.assertEqual(client.get('/api/leads',params={'scope':'bad'}).status_code,400)
