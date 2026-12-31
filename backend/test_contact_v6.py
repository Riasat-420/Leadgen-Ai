import unittest,json
from types import SimpleNamespace
from research.contact_v6 import (parse_exp,parse_tle,parse_kw,parse_hortons,parse_avenue,
    person_keys,contact_assess,build_checks,record,sources_for)
from research.qualification import assess,tracker_exclusions
from database import Lead
EXP='<div class="single-agent"><h3 class="name">Jane Sample</h3><p class="place">York</p><span>eXp agent since 2024</span><div class="agent-info"><ul><li>T: 07700 900123</li><li><a href="mailto:jane.sample@expuk.com">Email</a></li></ul></div><div class="agent-social"><a href="https://www.linkedin.com/in/jane-sample">LinkedIn</a></div></div>'
TLE='<article class="tle-expert"><section class="xhero"><div>Your Letting Expert · York</div><h1 id="x-name">Jane Sample</h1><a href="mailto:jane.sample@thelettingexperts.co.uk">Email</a><a href="tel:07700900123">Call</a></section>Jane runs an independent lettings business under The Letting Experts</article>'
KW='<h1>Jane Sample — trusted estate agent in York</h1><section><div>Sell your home with Jane Sample<a href="mailto:jane.sample@kwuk.com">Email</a><a href="tel:07700900123">Call</a></div></section><p>Independent Business Owner</p>'
HORTONS='<div class="agent-hero__content">LOCAL PARTNER YORK<h2 class="agent-hero__name">Jane Sample</h2><div class="agent-hero__meta"><span>Phone 07700 900123</span><span>Email jane.sample@hortons.co</span></div></div>'
def example():
    return parse_exp(EXP,'https://exp.uk.com/agents/results/','j',True)[0]
def lead_for(r):
    return Lead(business_name=r['business_name'],website=r['website'],category='Real Estate',country='UK',decision_maker_name=r['name'],decision_maker_title=r['decision_maker_title'],decision_maker_email=r['decision_maker_email'],decision_maker_phone=r['decision_maker_phone'],phone=r['business_phone'],email=r['business_email'])
class V6Tests(unittest.TestCase):
    def test_source_cards(self):
        self.assertEqual(example()['decision_maker_phone'],'07700900123')
        self.assertEqual(parse_tle(TLE,'https://www.thelettingexperts.co.uk/agents/jane-sample')['name'],'Jane Sample')
        self.assertEqual(parse_kw(KW,'https://kwuk.com/agent/jane-sample')['name'],'Jane Sample')
        self.assertEqual(parse_hortons(HORTONS,'https://hortons.co/agent/jane-sample/')['name'],'Jane Sample')
    def test_no_inferred_role_or_shared_mail(self):
        self.assertFalse(parse_exp(EXP,'https://exp.uk.com/agents/results/','j',False))
        self.assertFalse(parse_exp(EXP.replace('jane.sample@','info@'),'https://exp.uk.com/agents/results/','j',True))
    def test_no_cross_card_attribution(self):
        self.assertFalse(parse_exp(EXP.replace('T: 07700 900123','T:')+'<footer>07700900123</footer>','https://exp.uk.com/agents/results/','j',True))
        self.assertIsNone(parse_tle(TLE.replace('runs an independent lettings business','works in support'),'https://www.thelettingexperts.co.uk/agents/jane-sample'))
    def test_kw_rejects_mismatched_family_member_email(self):
        bad=KW.replace('Jane Sample','George Wragg').replace(
            'jane.sample@kwuk.com','sue.wragg@kwuk.com').replace(
            'Call</a>','Call</a><a href="https://suewragg.co.uk">Visit my website</a>')
        self.assertIsNone(parse_kw(bad,'https://kwuk.com/agent/george-wragg'))
        self.assertIsNotNone(parse_kw(bad.replace('sue.wragg@','george.wragg@').replace(
            'suewragg.co.uk','georgewragg.co.uk'),'https://kwuk.com/agent/george-wragg'))
        self.assertIsNotNone(parse_kw(bad.replace('sue.wragg@','gwragg@').replace(
            'suewragg.co.uk','georgewragg.co.uk'),'https://kwuk.com/agent/george-wragg'))
    def test_persisted_kw_misattribution_requires_review(self):
        r=parse_kw(KW.replace('Jane Sample','George Wragg').replace(
            'jane.sample@','george.wragg@'),'https://kwuk.com/agent/george-wragg')
        self.assertIsNotNone(r)
        # Simulate legacy evidence that asserted the wrong family member's route.
        r['decision_maker_email']='sue.wragg@kwuk.com'
        l=lead_for(r);checks=build_checks(r,'Real Estate','UK','UK')
        result=contact_assess(l,checks)
        self.assertEqual(result['status'],'needs_review')
        self.assertFalse(result['full'])
        self.assertIn('Named email does not match decision-maker identity',result['reasons'])
    def test_contact_vs_full(self):
        r=example();l=lead_for(r);checks=build_checks(r,'Real Estate','UK','UK')
        self.assertEqual(contact_assess(l,checks)['status'],'contact_qualified')
        self.assertEqual(assess(l,checks)['status'],'needs_review')
        checks['duplicate']={'source':'tracker'}
        self.assertEqual(contact_assess(l,checks)['status'],'needs_review')
    def test_edited_field_invalidates(self):
        r=example();l=lead_for(r);checks=build_checks(r,'Real Estate','UK','UK')
        l.decision_maker_phone='07700900456'
        self.assertEqual(contact_assess(l,checks)['status'],'needs_review')
    def test_person_dedupe_alias_and_shared_network(self):
        a=person_keys('Jane Sample','jane.sample@expuk.com','07700900123')
        b=person_keys('Jane Sample','jane.sample@exp.uk.com','+44 7700 900123')
        c=person_keys('John Sample','john.sample@expuk.com','07700900124')
        self.assertEqual(a,b);self.assertFalse(a&c)
        keys,count=tracker_exclusions([['Company Name','Company Website','Decision-maker Name','Decision-maker Email','Decision-maker Phone'],['Jane Estate','https://exp.uk.com','Jane Sample','jane.sample@expuk.com','07700900123']])
        self.assertTrue(keys&a);self.assertFalse(keys&c)
    def test_profile_registry(self):
        self.assertEqual(set(sources_for('Real Estate')),{'exp','kw','hortons','tle','avenue','nested'})
        self.assertEqual(sources_for('Roofing'),[])
    def test_fail_on_ambiguous_or_non_uk(self):
        self.assertIsNone(record('exp','Jane & John','York','jane@expuk.com','07700900123','https://exp.uk.com/agents/results/','test',role='Independent owner'))
        self.assertIsNone(record('exp','Jane Sample','Dubai','jane@expuk.com','07700900123','https://exp.uk.com/agents/results/','test',role='Independent owner'))
        self.assertIsNone(record('exp','Jane Sample','York','jane@expuk.com','07000900123','https://exp.uk.com/agents/results/','test',role='Independent owner'))
