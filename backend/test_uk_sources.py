import unittest
from research.niche_profiles import all_profiles
from research.uk_sources import RULES, matches
from research.website_batch import analyse, seed
from test_caller_policy import store, parsed


class UKSources(unittest.TestCase):
    def test_all_profiles(self):
        active = {p['name'] for p in all_profiles() if p.get('enabled', True)}
        self.assertEqual(set(RULES),active)
        self.assertNotIn('Australia',active)
        examples = ['estate agents','add to cart','roofing contractors','care home','road haulage',
                    'digital marketing agency','managed IT','interior design','recruitment agency',
                    'telemarketing','accountancy','plumbing services','electrical installation',
                    'building contractors','air conditioning','landscaping','office cleaning']
        for category,text in zip(RULES,examples,strict=True):
            with self.subTest(category=category):
                for sentence, expected in [(text,True),('general enquiries',False)]:
                    site=store()
                    site['pages'][0]=parsed('<title>Example Goods</title><p>York YO1 7AB United Kingdom</p>'
                                            '<p>We offer '+sentence+'</p>','https://example.test')
                    _, checks, decision=analyse(seed('Example Goods','https://example.test'),category,1,site)
                    self.assertEqual(decision.eligible,expected,(decision,checks['fit']))
                    self.assertEqual('niche' in checks['fit_evidence'],expected)

    def test_shared_codes(self):
        self.assertEqual(list(matches('Sample Plumbing Limited',{'43220'})),[('Plumbing','43220')])
        self.assertFalse(list(matches('Sample Limited',{'43220','73110','74100'})))
