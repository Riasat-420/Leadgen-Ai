import unittest
from datetime import datetime,timezone
from types import SimpleNamespace
from research.dashboard_quality import classify
class RetainedAgencyTests(unittest.TestCase):
    def fixture(self):
        l=SimpleNamespace(business_name='Example Goods',website='https://example.com',country='UK',category='Ecommerce',decision_maker_name='Jane Smith',decision_maker_title='Director',phone='01234123456',email='',decision_maker_phone='',decision_maker_email='',qualification_status='needs_review',research_status='pending',address='',city='')
        c={'fit':dict(identity=True,niche=True,geography=True),'retained_agency_quality':{'version':1,'provenance':'prior_delivered_verified_agency_batch','direct_contact_status':'attempted_unavailable','record':{'business_name':l.business_name,'website':l.website,'decision_maker_name':l.decision_maker_name,'decision_maker_title':l.decision_maker_title,'phone':l.phone},'source_urls':['https://example.com/about','https://example.com/contact'],'audited_at':datetime.now(timezone.utc).isoformat(),'route_type':'business_phone','route_value':l.phone}}
        return l,c
    def test_expired_or_email_only_not_qualified(self):
        lead,c=self.fixture()
        c['retained_agency_quality']['audited_at']='2000-01-01T00:00:00Z'
        self.assertEqual(classify(lead,c)['tier'],'needs_review')
        lead,c=self.fixture()
        lead.phone='';lead.email='info@example.com'
        m=c['retained_agency_quality']
        m['record'].update(phone='',email=lead.email)
        m.update(route_type='business_email',route_value=lead.email)
        self.assertEqual(classify(lead,c)['tier'],'needs_review')
    def test_exact_retention_not_live(self):
        l,c=self.fixture();q=classify(l,c)
        self.assertTrue(q['agency_qualified']);self.assertFalse(q['evidence_verified'])
    def test_changed_record_no_retention(self):
        l,c=self.fixture();l.phone='01234123457';self.assertEqual(classify(l,c)['tier'],'needs_review')
        l,c=self.fixture();l.decision_maker_name='Other Person';self.assertEqual(classify(l,c)['tier'],'needs_review')
    def test_no_source_or_duplicate(self):
        l,c=self.fixture();c['retained_agency_quality']['source_urls']=[];self.assertEqual(classify(l,c)['tier'],'needs_review')
        l,c=self.fixture();c['duplicate']=True;self.assertEqual(classify(l,c)['tier'],'needs_review')
    def test_audit_hold_takes_precedence(self):
        l,c=self.fixture()
        c['manual_audit_20261231']={'result':'needs_review','reason':'Conflicting attribution'}
        self.assertEqual(classify(l,c)['tier'],'needs_review')
