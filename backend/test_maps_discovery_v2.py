"""Offline regression tests for geographic and duplicate discovery safeguards."""
import unittest
from research.qualification import explicit_non_uk_address, geo_match
from scrapers.google_maps import maps_search_locations, qualified_discovery_reason

class MapsDiscoveryTests(unittest.TestCase):
    def test_uk_wide_expands_bounded_regional_queries(self):
        scopes=maps_search_locations('Real Estate independent estate agents in United Kingdom','United Kingdom','United Kingdom','qualified')
        self.assertEqual(len(scopes),12)
        self.assertEqual(len(set(scopes)),12)
        self.assertTrue(all(s.endswith(', United Kingdom') for s in scopes))
        self.assertTrue(any('in Cardiff' in s for s in scopes))
        self.assertTrue(any('in Belfast' in s for s in scopes))
        self.assertTrue(any('in Glasgow' in s for s in scopes))
        self.assertTrue(all('in United Kingdom,' not in s for s in scopes))
    def test_specific_city_and_scotland_respected(self):
        self.assertEqual(maps_search_locations('Estate agents in Bristol','Bristol','UK','qualified'),['Estate agents in Bristol, UK'])
        scopes=maps_search_locations('Estate agents in Scotland','Scotland','UK','qualified')
        self.assertEqual(len(scopes),4)
        self.assertTrue(all(s.endswith(', United Kingdom') for s in scopes))
        self.assertTrue(any('Edinburgh' in s for s in scopes))
        self.assertFalse(any('Bristol' in s for s in scopes))
    def test_foreign_listing_pre_filtered_and_rejects_uk_marketing_copy(self):
        data={'address':'F11 Markaz, Islamabad, 44000, Pakistan','website':'https://example.pk'}
        self.assertEqual(qualified_discovery_reason(data,'UK',set(),set()),'non_uk')
        self.assertFalse(geo_match('UK','UK',data['address'],'We buy property in the United Kingdom'))
        self.assertTrue(explicit_non_uk_address('First Floor, Bahria Town, Rawalpindi, 46000'))
    def test_uk_or_unknown_address_not_false_excluded(self):
        self.assertEqual(qualified_discovery_reason({'address':'Pakistan House, London W8 7RW, UK'},'UK',set(),set()),'')
        self.assertEqual(qualified_discovery_reason({'address':'','website':'https://example.co.uk'},'UK',set(),set()),'')
        self.assertFalse(geo_match('UK','UK','','No location evidence available'))
    def test_phone_or_domain_duplicate_normalization(self):
        a={'website':'https://www.example.co.uk/team','phone':'+44 (0)117 496 0000'}
        self.assertEqual(qualified_discovery_reason(a,'UK',{'example.co.uk'},set()),'duplicate')
        self.assertEqual(qualified_discovery_reason(a,'UK',set(),{'01174960000'}),'duplicate')
        self.assertEqual(qualified_discovery_reason(a,'UK',{'other.co.uk'},{'01174960001'}),'')
    def test_non_uk_scope_not_filtered_by_uk_specific_rule(self):
        self.assertEqual(qualified_discovery_reason({'address':'Islamabad, Pakistan'},'Pakistan',set(),set()),'')

if __name__=='__main__': unittest.main()
