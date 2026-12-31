import unittest
from types import SimpleNamespace
from research.niche_role_adapter import role_candidates,agency_marker
class NicheRoleTests(unittest.TestCase):
    def lead(self,**kw):
        return SimpleNamespace(**{'category':'Ecommerce','business_name':'Example Goods','website':'https://example.com','country':'UK','decision_maker_name':'Jane Smith','decision_maker_title':'Founder','phone':'01234123456','email':'','decision_maker_phone':'','decision_maker_email':'',**kw})
    def pages(self,text):
        return [{'url':'https://example.com/about','title':'Example Goods','text':text},{'url':'https://example.com/contact','text':'Example Goods contact'}]
    def checks(self):
        return {'fit':dict(identity=True,niche=True,geography=True),'contact_evidence':{'decision_maker_name':{'value':'Jane Smith','source_url':'https://example.com/about'},'decision_maker_title':{'value':'Founder','source_url':'https://example.com/about'},'business_phone':{'value':'01234123456','source_url':'https://example.com/contact'}}}
    def test_founder_and_director_text(self):
        for txt in ('Founder Jane Smith is our leader.','Jane Smith (Founder)','Name: Jane Smith Position: Founder Profile: Jane','our current owner, Jane Smith.'):
            with self.subTest(txt=txt):self.assertEqual(role_candidates(self.lead(),self.pages(txt))[0]['name'],'Jane Smith')
    def test_former_and_historical_roles_refused(self):
        for txt in ('Our former founder Jane Smith is retired.','Founded by Jane Smith in 1980.','Founder Jane is a designer.','Jane Smith (Director) of a guild'):
            with self.subTest(txt=txt):self.assertEqual(role_candidates(self.lead(),self.pages(txt)),[])
    def test_wrong_host_and_niche(self):
        self.assertFalse(role_candidates(self.lead(category='Healthcare'),self.pages('Founder Jane Smith is our leader.')))
        self.assertFalse(role_candidates(self.lead(),[{'url':'https://other.example/about','title':'Example Goods','text':'Founder Jane Smith is a leader.'}]))
    def test_agency_requires_two_meaningful_lanes(self):
        p=self.pages('Founder Jane Smith is our leader.')
        self.assertIsNone(agency_marker(self.lead(),self.checks(),p,[{'url':'https://youtube.com','title':'YouTube'}]))
        marker=agency_marker(self.lead(),self.checks(),p,[{'url':'https://example.com/about','title':'Example Goods'}])
        self.assertEqual(marker['route_type'],'business_phone')
        self.assertEqual(marker['subtype'],'agency_qualified')
    def test_agency_rejects_missing_evidence_and_duplicate(self):
        p=self.pages('Founder Jane Smith is our leader.')
        a=self.checks();a['duplicate']=True
        self.assertIsNone(agency_marker(self.lead(),a,p,[{'url':'https://example.com/about'}]))
        a=self.checks();a['contact_evidence'].pop('decision_maker_name')
        self.assertIsNone(agency_marker(self.lead(),a,p,[{'url':'https://example.com/about'}]))
    def test_no_direct_contact_invented(self):
        p=role_candidates(self.lead(),self.pages('Jane Smith (Founder)'))[0]
        self.assertEqual(p['email'],'');self.assertNotIn('work_phone',p)
