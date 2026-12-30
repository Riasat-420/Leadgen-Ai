import json,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from database import Base,Lead,ScrapeJob,get_db
from routers import workspace_v6,scraper
from test_contact_v6 import example,lead_for
from research.contact_v6 import build_checks
from research.niche_profiles import CONFIG_PATH

class WorkspaceTests(unittest.TestCase):
 def setUp(self):
  self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
  Base.metadata.create_all(self.engine);self.db=sessionmaker(bind=self.engine)
  app=FastAPI();app.include_router(workspace_v6.router);app.include_router(scraper.router)
  def session():
   with self.db() as db:yield db
  app.dependency_overrides[get_db]=session
  self.client=TestClient(app);self.addCleanup(self.engine.dispose)
 def test_live_metrics_no_placeholder(self):
  r=example();l=lead_for(r);l.research_status='completed';l.qualification_status='contact_qualified';l.research_checks=json.dumps(build_checks(r,'Real Estate','UK','UK'))
  with self.db() as db:
   db.add(l);db.add(Lead(business_name='Raw',category='Real Estate',research_status='pending',qualification_status='needs_review'))
   db.commit()
  with patch.object(workspace_v6,'health',return_value={'leadgen':'healthy','firecrawl':'healthy'}):
   data=self.client.get('/api/research/v6/overview?days=7').json()
  self.assertEqual(data['totals']['discovered'],2)
  self.assertEqual(data['totals']['contact_qualified'],1)
  self.assertEqual(data['totals']['fully_enriched'],0)
  self.assertEqual(data['totals']['needs_review'],1)
  self.assertEqual(len(data['daily']),7)
 def test_source_metrics(self):
  r=example();l=lead_for(r);l.research_status='completed';l.qualification_status='contact_qualified';l.research_checks=json.dumps(build_checks(r,'Real Estate','UK','UK'))
  with self.db() as db:
   db.add(l);db.add(ScrapeJob(query='Test',category='Real Estate',status='completed',task_payload=json.dumps({'source_metrics':{'source_counts':{'exp':4},'eligible_source_counts':{'exp':2},'errors':{}}})));db.commit()
  data=self.client.get('/api/research/v6/sources').json()
  exp=next(x for x in data['sources'] if x['adapter']=='exp')
  self.assertEqual((exp['discovered'],exp['eligible'],exp['contact_qualified'],exp['yield_pct']),(4,2,1,25))
 def test_paid_cap_required(self):
  with patch('scrapers.apify_maps.launch') as launch:
   resp=self.client.post('/api/scrape/start',json={'provider':'apify','allow_paid':True,'city':'York','category':'Real Estate','country':'UK','max_results':20})
   self.assertEqual(resp.status_code,400);launch.assert_not_called()
 def test_source_config_reversible(self):
  p=Path(__file__).resolve().parent/('niche-profiles-test-'+uuid.uuid4().hex+'.json')
  try:
   p.write_text(CONFIG_PATH.read_text(encoding='utf8'),encoding='utf8')
   with patch.object(workspace_v6,'CONFIG_PATH',p):
    self.assertEqual(self.client.post('/api/research/v6/source-toggle',json={'adapter':'bad','enabled':True}).status_code,400)
    self.assertEqual(self.client.post('/api/research/v6/source-toggle',json={'adapter':'exp','enabled':False}).status_code,200)
    self.assertNotIn('exp',next(x for x in json.loads(p.read_text())['profiles'] if x['name']=='Real Estate')['contact_adapters'])
    r=self.client.post('/api/research/v6/niche',json={'name':'Bricklaying','aliases':['bricklayers'],'phone_policy':'dual','enabled':True})
    self.assertEqual(r.status_code,200)
    r=self.client.post('/api/research/v6/source-suggestion',json={'niche':'Bricklaying','label':'Example association','url':'https://example.org/public-members'})
    self.assertEqual(r.status_code,200)
    row=next(x for x in json.loads(p.read_text())['profiles'] if x['name']=='Bricklaying')
    self.assertFalse(row['sources'][0]['enabled']);self.assertTrue(row['require_source_evidence'])
  finally:
   p.unlink(missing_ok=True)

class SafeControlAndExportTests(unittest.TestCase):
 def setUp(self):
  self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
  Base.metadata.create_all(self.engine);self.db=sessionmaker(bind=self.engine)
  app=FastAPI();app.include_router(scraper.router)
  def session():
   with self.db() as db:yield db
  app.dependency_overrides[get_db]=session;self.client=TestClient(app);self.addCleanup(self.engine.dispose)
 def test_contact_export_does_not_leak_to_full(self):
  from io import BytesIO
  from openpyxl import load_workbook
  r=example();l=lead_for(r);l.qualification_status='contact_qualified';l.research_status='completed';l.research_checks=json.dumps(build_checks(r,'Real Estate','UK','UK'))
  with self.db() as db:
   j=ScrapeJob(query='Test',category='Real Estate',status='completed',task_payload=json.dumps({'mode':'contact_qualified','provider':'contact_first_v6','limit':100}));db.add(j);db.flush();jid=j.id
   l.scrape_job_id=jid;db.add(l);db.add(Lead(business_name='Incomplete',scrape_job_id=jid,qualification_status='needs_review'));db.commit()
  contact=self.client.get(f'/api/scrape/{jid}/export?file_format=xlsx&tier=contact')
  self.assertEqual(contact.status_code,200)
  b=load_workbook(BytesIO(contact.content));ws=b.worksheets[0];self.assertEqual(ws.max_row,2);self.assertEqual(ws.max_column,15)
  self.assertEqual(ws['H2'].value,'07700900123');self.assertEqual(ws['H2'].data_type,'s')
  self.assertFalse(ws['D2'].value);self.assertEqual(ws['N1'].value,'Column 14')
  full=self.client.get(f'/api/scrape/{jid}/export?file_format=xlsx&tier=full')
  self.assertEqual(full.status_code,200);wb=load_workbook(BytesIO(full.content));self.assertEqual(wb.worksheets[0].max_row,1)
 def test_disposable_job_controls(self):
  with self.db() as db:
   j=ScrapeJob(query='Isolated test job',status='running',task_payload=json.dumps({'provider':'contact_first_v6'}));db.add(j);db.commit();jid=j.id
  self.assertEqual(self.client.post(f'/api/scrape/{jid}/pause').json()['status'],'paused')
  self.assertEqual(self.client.post(f'/api/scrape/{jid}/resume').json()['status'],'running')
  self.assertEqual(self.client.post(f'/api/scrape/{jid}/cancel').json()['status'],'cancelled')

class BrandingTests(unittest.TestCase):
 def test_profile_whitelabel_persists_and_logo_is_validated(self):
  engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
  Base.metadata.create_all(engine);sessions=sessionmaker(bind=engine);self.addCleanup(engine.dispose)
  app=FastAPI();app.include_router(workspace_v6.router)
  def session():
   with sessions() as db:yield db
  app.dependency_overrides[get_db]=session
  client=TestClient(app)
  original=client.get('/api/research/v6/branding').json()['branding']
  self.assertEqual(original['display_name'],'Muhammad Riasat Ali')
  data={**original,'app_name':'Example Research','greeting_name':'Dev Riasat','attribution':'','accent':'#2468AC'}
  self.assertEqual(client.post('/api/research/v6/branding',json=data).status_code,200)
  self.assertEqual(client.get('/api/research/v6/branding').json()['branding']['app_name'],'Example Research')
  bad={**data,'logo_data':'data:image/svg+xml;base64,PHN2Zz4='}
  self.assertEqual(client.post('/api/research/v6/branding',json=bad).status_code,400)
  self.assertEqual(client.get('/api/research/v6/branding').json()['branding']['logo_data'],'')
