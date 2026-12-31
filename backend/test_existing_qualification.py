"""Offline regression tests for requalifying saved lead rows."""
import json
import unittest
from unittest.mock import patch,AsyncMock
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from database import Base,Lead,get_db
from routers import research
from research import pipeline
from test_qualification_v2 import fixture

class ExistingQualificationTests(unittest.TestCase):
    def test_v7_rechecks_legacy_and_prior_v5_but_not_completed_v7(self):
        eng=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        Base.metadata.create_all(eng); sessions=sessionmaker(bind=eng)
        try:
            with sessions() as db:
                imported=Lead(business_name='Import',research_status='pending',qualification_status='needs_review')
                legacy=Lead(business_name='Legacy',research_status='completed',qualification_status='qualified')
                checked=Lead(business_name='Checked',research_status='completed',qualification_status='needs_review',research_checks=json.dumps({'existing_qualification_checked':True,'existing_qualification_revision':7,'qualification':{'version':5}}))
                qualified=Lead(business_name='Qualified',research_status='completed',qualification_status='qualified',research_checks=json.dumps({'qualification':{'version':5}}))
                db.add_all([imported,legacy,checked,qualified]);db.commit()
                expected={imported.id,legacy.id,qualified.id}
            app=FastAPI();app.include_router(research.router)
            def dep():
                with sessions() as db: yield db
            app.dependency_overrides[get_db]=dep
            seen=[]
            def fake(ids,target,progress):
                seen.extend(ids)
                for i in ids: progress('review')
                self.assertEqual(target,{'category':'Estate agents','city':'UK'})
            with patch.object(research,'process_existing_leads',side_effect=fake),patch.object(research,'_existing_runs',{}),TestClient(app) as client:
                r=client.post('/api/research/qualify-existing',json={'category':'Estate agents','city':'UK'})
                self.assertEqual(r.status_code,200,r.text)
                state=client.get('/api/research/qualify-existing/'+r.json()['run_id']).json()
                self.assertEqual(state['processed'],3)
                self.assertEqual(state['review'],3)
                self.assertFalse(state['paid']);self.assertEqual(state['revision'],71)
                self.assertEqual(set(seen),expected)
        finally: eng.dispose()

class ExistingPipelineTest(unittest.IsolatedAsyncioTestCase):
    async def test_imported_scope_and_preserved_caller_status(self):
        lead,result,_=fixture()
        lead.status='contacted';lead.category=None;lead.city=None;lead.remarks='Follow up next week'
        db=SimpleNamespace(commit=lambda:None)
        async def search(*args): return {'results':[],'provider':'test','errors':[]}
        with patch.object(pipeline,'RESEARCH_GATE_ENABLED',True),patch.object(pipeline,'_job_signals',new=AsyncMock(return_value=('none',{'results':[]}))),patch.object(pipeline,'analyze_lead') as gemini,patch.object(pipeline,'deep_research_lead') as openai:
            out=await pipeline.enrich_lead(lead,db,website_crawler=AsyncMock(return_value=result),public_searcher=search,qualified_mode=True,target={'category':'estate agents','city':'York'},preserve_status=True)
        self.assertEqual(out['status'],'completed')
        self.assertEqual(lead.qualification_status,'qualified')
        self.assertEqual(lead.status,'contacted')
        self.assertEqual(lead.remarks,'Follow up next week')
        self.assertEqual(lead.category,'estate agents')
        gemini.assert_not_called();openai.assert_not_called()
