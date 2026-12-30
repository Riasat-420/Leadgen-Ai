"""Regression tests for the v4 source-led enrichment changes."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from research.qualification import niche_match, contact_evidence, assess, geo_match
from research.company_registry import lookup_registry, parse_officers, exact_named_mail
from scrapers.site_crawler import parse_page, apply_crawl, contact_link_priority
from research import pipeline
from database import Lead
from test_qualification_v2 import fixture
HOME='https://example-roof.test/'
TENDER='https://example-roof.test/work-with-us/'
PAGE="""<html><title>Example Roofing Ltd | Roofing contractors in Exeter</title><body>
<header><a href='tel:01392321396'>01392 321396</a></header>
<a href='/work-with-us/'>Work With Us</a><a href='/our-people/'>Our People</a>
<h1>Example Roofing Ltd</h1><p>Roofing contractors in Exeter, England EX5 2GG. We install new roofs.</p>
<div class='elementor-column'><div class='elementor-widget-heading'><h4>Nick Flavin</h4></div>
<div class='elementor-widget-heading'><h5>Managing Director</h5></div>
<div><p>Tel: <a href='tel:01392321396'>01392 321396</a><br>Email: <a href='mailto:nick@example-roof.test'>nick@example-roof.test</a></p></div></div>
<div class='elementor-column'><div><h4>Paul Flavin</h4></div><div><h5>Senior Contracts Manager</h5></div>
<p><a href='tel:01392321396'>01392 321396</a><a href='mailto:paul@example-roof.test'>paul@example-roof.test</a></p></div>
<footer>Office: <a href='tel:01392321396'>01392 321396</a><a href='mailto:sales@example-roof.test'>sales@example-roof.test</a></footer>
</body></html>"""
class V4Tests(unittest.TestCase):
    def test_tender_discovery_and_shared_office_not_direct(self):
        data=parse_page(PAGE,TENDER)
        self.assertIn(TENDER,data['links'])
        self.assertLess(contact_link_priority(TENDER),contact_link_priority(HOME+'careers/'))
        result={'status':'completed','pages':[{'url':TENDER,**data}],**{k:data[k] for k in ('emails','phones','people','socials')}}
        lead=Lead(business_name='Example Roofing Ltd',website=HOME,country='UK',city='Exeter',category='Roofing contractor')
        apply_crawl(lead,result)
        self.assertEqual(lead.decision_maker_name,'Nick Flavin')
        self.assertEqual(lead.decision_maker_email,'nick@example-roof.test')
        self.assertEqual(lead.phone,'01392321396')
        self.assertEqual(lead.email,'sales@example-roof.test')
        self.assertFalse(lead.decision_maker_phone)
        ev=contact_evidence(lead,result)
        self.assertNotIn('decision_maker_phone',ev)
        self.assertIn('business_phone',ev)
    def test_supplier_does_not_match_contractor(self):
        self.assertFalse(niche_match('Roofing contractor','We stock roofing supplies and provide roofing contractors with quality materials.','Roofing supply store'))
        self.assertFalse(niche_match('Roofers','Roofing materials supplier, add to basket; roofing contractors welcome.'))
        self.assertTrue(niche_match('Roofing contractor','Independent roofing contractor. We install flat roofs and undertake roof repairs.','Roofing contractor'))
        self.assertFalse(niche_match('estate agents','Residential property sales, development and investment','Property developer'))
    def test_crown_dependencies_excluded(self):
        self.assertFalse(geo_match('UK','UK','St Helier, Jersey JE2 4AB','Estate agents in Jersey'))
    def test_exact_published_mail(self):
        self.assertEqual(exact_named_mail('Nick Flavin',['nick.flavin@example.test'],'example.test'),'nick.flavin@example.test')
        self.assertEqual(exact_named_mail('Nick Flavin',['nick@example.test'],'example.test'),'')
        self.assertEqual(exact_named_mail('Nick Flavin',['nick.flavin@other.test'],'example.test'),'')
class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_linked_registration_matches_active_director_not_resigned(self):
        lead=SimpleNamespace(country='UK',business_name='Example Roofing Ltd',city='Exeter',address='Exeter EX5 2GG')
        pages=[{'title':'Example Roofing Ltd', 'text':'Example Roofing Ltd. Registered number: 03049531. Exeter EX5 2GG'}]
        async def get(url):
            if url.endswith('/officers'):
                return """<div class='appointment-1'><a href='/officers/abc/appointments'>FLAVIN, Nick</a><dl><dt>Role Active</dt><dd>Director</dd></dl></div><div class='appointment-2'><a href='/officers/def/appointments'>SMITH, Paul</a><dl><dt>Role Resigned</dt><dd>Director</dd></dl></div>"""
            return '<h1>EXAMPLE ROOFING LIMITED</h1><dd id="company-status">Active</dd>'
        result=await lookup_registry(lead,pages,fetch=get)
        self.assertEqual(result['status'],'matched',result)
        self.assertEqual(result['people'],[{'name':'Nick Flavin','title':'Director'}])
    async def test_unrelated_registration_rejected(self):
        lead=SimpleNamespace(country='UK',business_name='Example Roofing Ltd',city='Exeter',address='Exeter')
        pages=[{'title':'Example Roofing Ltd','text':'Example Roofing Ltd. Registered number: 03049531.'}]
        async def get(url):return '<h1>UNRELATED LIMITED</h1><dd id="company-status">Active</dd>'
        result=await lookup_registry(lead,pages,fetch=get)
        self.assertEqual(result['status'],'company_name_mismatch')
