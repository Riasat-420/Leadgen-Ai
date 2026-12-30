import unittest,json
from types import SimpleNamespace
from research.dashboard_quality import classify
from database import Base,Lead,get_db
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import leads,workspace_v6
from unittest.mock import patch

def sample(**kw):
 d=dict(business_name='Example Estate Agencies',website='https://example.com',country='UK',city='York',category='Real Estate',source='google_sheet_import',decision_maker_name='Jane Smith',decision_maker_title='Director',decision_maker_phone='07700900123',decision_maker_email='',phone='',email='',qualification_status='needs_review',research_status='pending')
 d.update(kw);return d

class DashboardQualityTests(unittest.TestCase):
 def test_named_phone_qualified_without_email(self):
  q=classify(SimpleNamespace(**sample()))
  self.assertEqual(q['tier'],'qualified'); self.assertFalse(q['evidence_verified'])
 def test_separate_full(self):
  q=classify(SimpleNamespace(**sample(phone='01904600123',email='info@example.com',decision_maker_email='jane.smith@example.com')))
  self.assertEqual(q['tier'],'fully_enriched');self.assertFalse(q['full_evidence_verified'])
 def test_named_director_single_route_and_unattributed_switchboard(self):
  self.assertEqual(classify(SimpleNamespace(**sample(phone='07700900123')))['tier'],'qualified')
  self.assertEqual(classify(SimpleNamespace(**sample(phone='01904600123',decision_maker_phone='')))['tier'],'needs_review')
  self.assertEqual(classify(SimpleNamespace(**sample(phone='07700900123',decision_maker_title='Sales Manager')))['tier'],'needs_review')
 def test_single_agent_own_complete_details(self):
  q=classify(SimpleNamespace(**sample(business_name='Jane Smith Estate Agent',decision_maker_title='Independent estate agent',phone='07700900123',email='jane.smith@example.com',decision_maker_email='jane.smith@example.com')))
  self.assertEqual(q['tier'],'qualified');self.assertTrue(q['sole_agent'])
 def test_single_agent_missing_email_review(self):
  self.assertEqual(classify(SimpleNamespace(**sample(decision_maker_title='Self-employed estate agent')))['tier'],'needs_review')
 def test_missing_role_phone_and_non_uk(self):
  for x in [dict(decision_maker_name='Unknown'),dict(decision_maker_title=''),dict(decision_maker_phone=''),dict(country='Australia'),dict(decision_maker_title='Sales Negotiator')]:
   self.assertEqual(classify(SimpleNamespace(**sample(**x)))['tier'],'needs_review')
 def test_rejected_retained(self):
  self.assertEqual(classify(SimpleNamespace(**sample(qualification_status='rejected')))['tier'],'rejected')
 def test_list_dashboard_tiers_match_totals(self):
  engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False});Base.metadata.create_all(engine);sessions=sessionmaker(bind=engine)
  self.addCleanup(engine.dispose)
  with sessions() as db:
   for d in [sample(),sample(business_name='Full test',decision_maker_name='David Smith',decision_maker_email='david@example.com',decision_maker_phone='07700900124',phone='01904600123',email='info@example.com'),sample(business_name='No contact',decision_maker_phone='')]:db.add(Lead(**d))
   db.commit()
  app=FastAPI();app.include_router(leads.router);app.include_router(workspace_v6.router)
  def sess():
   with sessions() as db:yield db
  app.dependency_overrides[get_db]=sess;client=TestClient(app)
  with patch.object(workspace_v6,'health',return_value={'leadgen':'healthy','firecrawl':'healthy'}):
   totals=client.get('/api/research/v6/overview').json()['totals']
  self.assertEqual(totals['discovered'],3);self.assertEqual(totals['qualified'],1);self.assertEqual(totals['fully_enriched'],1);self.assertEqual(totals['needs_review'],1)
  self.assertEqual(totals['verified_contact'],0)
  for tier in ('qualified','fully_enriched','needs_review'):
   response=client.get('/api/leads',params={'dashboard_tier':tier,'research_status':'any','page_size':1})
   self.assertEqual(response.status_code,200)
   x=response.json();self.assertEqual(x['total'],totals[tier]);self.assertEqual(x['leads'][0]['dashboard_quality']['tier'],tier)
  # Original strict filters continue to exclude unverified rows.
  self.assertEqual(client.get('/api/leads',params={'qualification_status':'qualified','research_status':'any'}).json()['total'],0)
