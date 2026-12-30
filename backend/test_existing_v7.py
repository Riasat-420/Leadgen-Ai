import unittest, json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from research import existing_v7 as v

class V7Tests(unittest.IsolatedAsyncioTestCase):
    def lead(self):
        return SimpleNamespace(id=None,business_name='Oak Example Agency',category='Real Estate',country='United Kingdom',city='York',address='York YO1 7AB',website='https://oakexample.co.uk/',email='',phone='',decision_maker_name='Emma Smith',decision_maker_title='Director',decision_maker_email='',decision_maker_phone='07123456789',linkedin_profile='',research_checks=None,research_sources=None,qualification_status='needs_review',research_status='pending')
    async def test_fills_missing_and_keeps_existing(self):
        lead=self.lead()
        p={'url':lead.website,'title':'Oak Example Agency','text':'Oak Example Agency estate agents in York YO1 7AB','people':[{'name':'Emma Smith','title':'Director','email':'emma@oakexample.co.uk','work_phone':'07123456789'}], 'business_emails':['info@oakexample.co.uk'],'business_phones':['01904123456'],'links':[], 'socials':[]}
        result=await v.enrich(lead,SimpleNamespace(commit=lambda:None),reader=AsyncMock(return_value=p),searcher=AsyncMock(return_value={'results':[],'errors':[]}))
        self.assertEqual(lead.decision_maker_phone,'07123456789')
        self.assertEqual(lead.decision_maker_email,'emma@oakexample.co.uk')
        self.assertEqual(lead.email,'info@oakexample.co.uk')
        self.assertEqual(lead.phone,'01904123456')
        self.assertEqual(result['outcome'],'qualified')
        self.assertEqual(len(result['fields_added']),3)
        self.assertFalse(json.loads(lead.research_checks)['new_export_eligible'])
    async def test_disagreement_preserved_and_no_directory_office(self):
        lead=self.lead();lead.website='https://thepracticerooms.co.uk/person/emma'
        p={'url':lead.website,'title':'Emma Smith','text':'Emma Smith estate agents York YO1 7AB', 'people':[{'name':'Emma Smith','title':'Director','email':'emma@example.co.uk','work_phone':'07912345678'}], 'business_emails':['info@thepracticerooms.co.uk'],'business_phones':['01904123456'],'links':[], 'socials':[], 'html':'<h1>Emma Smith</h1>'}
        result=await v.enrich(lead,SimpleNamespace(commit=lambda:None),reader=AsyncMock(return_value=p),searcher=AsyncMock(return_value={'results':[],'errors':[]}))
        self.assertEqual(lead.decision_maker_phone,'07123456789')
        self.assertEqual(lead.phone,'')
        self.assertEqual(lead.email,'')
        self.assertNotEqual(result['outcome'],'qualified')
        self.assertTrue(json.loads(lead.research_checks)['conflicts'])
    async def test_provider_failure_preserves_data_and_reports_retry(self):
        lead=self.lead();lead.email='info@oakexample.co.uk'
        result=await v.enrich(lead,SimpleNamespace(commit=lambda:None),reader=AsyncMock(side_effect=TimeoutError),searcher=AsyncMock(return_value={'results':[],'errors':[{'error':'timeout'}]}))
        self.assertTrue(result['retryable'])
        self.assertEqual(lead.email,'info@oakexample.co.uk')
        self.assertEqual(lead.decision_maker_phone,'07123456789')
        self.assertEqual(result['outcome'],'review')
    async def test_business_number_not_copied_as_direct(self):
        lead=self.lead();lead.decision_maker_phone='';lead.phone='01904123456'
        c={'contact_evidence':{},'conflicts':[]}
        self.assertFalse(v.record(lead,c,'decision_maker_phone','01904123456',lead.website,'card'))
        self.assertFalse(lead.decision_maker_phone)
    async def test_free_search_fallback(self):
        v.SEARCH_HEALTH.clear()
        with patch.object(v,'duckduckgo_search',AsyncMock(side_effect=TimeoutError)),patch.object(v,'bing_rss',AsyncMock(return_value=[{'url':'https://example.com/','title':'Example'}])),patch.object(v.CACHE,'rate_limit',AsyncMock()):
            out=await v.free_search('test',1)
            self.assertEqual(out['provider'],'bing_rss')
        v.SEARCH_HEALTH.clear()

if __name__=='__main__':unittest.main()
