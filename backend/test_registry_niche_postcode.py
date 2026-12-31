import unittest
from types import SimpleNamespace
from research.company_registry import lookup_registry,official_address_postcode
class RegistryPostcodeTests(unittest.IsolatedAsyncioTestCase):
    def lead(self):return SimpleNamespace(country='UK',city='UK',address='',business_name='Example Goods Ltd',website='https://example.com')
    def pages(self,postcode='AB1 2CD'):
        return [{'url':'https://example.com/contact','title':'Example Goods Ltd','text':'Example Goods Ltd Physical address: 1 Example Road '+postcode}]
    async def test_exact_official_postcode_national_match(self):
        async def get(url):
            if '/search/' in url:return '<li class="type-company"><a href="/company/12345678">EXAMPLE GOODS LIMITED</a> AB1 2CD</li><li class="type-company"><a href="/company/11223344">EXAMPLE GOODS LIMITED</a> AB1 2CE</li>'
            if url.endswith('/officers'):return '<div class="appointment-1"><a href="/officers/abc/appointments">SMITH, Jane</a><dl><dt>Role Active</dt><dd>Director</dd></dl></div>'
            return '<h1>EXAMPLE GOODS LIMITED</h1><dd id="company-status">Active</dd><p>AB1 2CD</p>'
        r=await lookup_registry(self.lead(),self.pages(),fetch=get)
        self.assertEqual(r['status'],'matched',r)
        self.assertEqual(r['company_number'],'12345678')
        self.assertEqual(r['identity_basis'],'exact_first_party_postcode')
    async def test_wrong_full_postcode_not_accepted(self):
        async def get(url):return '<li class="type-company"><a href="/company/12345678">EXAMPLE GOODS LIMITED</a> AB1 2CE</li>'
        r=await lookup_registry(self.lead(),self.pages(),fetch=get)
        self.assertEqual(r['status'],'no_unique_company')
    def test_ambiguous_and_third_party(self):
        self.assertEqual(official_address_postcode(self.lead(),self.pages()+self.pages('AB1 2CE')),'')
        self.assertEqual(official_address_postcode(self.lead(),[{'url':'https://other.com/contact','text':'Physical address: 1 Road AB1 2CD'}]),'')
