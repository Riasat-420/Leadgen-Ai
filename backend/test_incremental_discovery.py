import unittest
from collections import Counter
from datetime import datetime,timezone
from research.contact_v6 import collect,profile_key,sitemap_locations,person_keys
from routers.enrichment import candidate_seeds
from research.qualification import exclusion_keys

BASE='https://kwuk.com/agent/'
def card(name,email,phone):
    return f'<h1>{name} - trusted estate agent in York</h1><section><div>Sell your home with {name}<a href="mailto:{email}">Email</a><a href="tel:{phone}">Call</a></div></section><p>Independent Business Owner</p>'
class Reader:
    def __init__(self,mapping):
        self.mapping=mapping;self.pages=Counter();self.errors=Counter();self.reads=[]
    async def read(self,url,**kwargs):
        self.reads.append(url);self.pages['kwuk.com']+=1
        return self.mapping[url]
    async def close(self):pass
def sitemap(*names):return '<urlset>'+''.join('<url><loc>'+BASE+n+'</loc></url>' for n in names)+'</urlset>'

class IncrementalDiscovery(unittest.IsolatedAsyncioTestCase):
    async def test_known_url_skip_recent_skip_and_early_provisional(self):
        r=Reader({'https://kwuk.com/sitemap.xml':sitemap('existing','recent','new','duplicate'),
            BASE+'new':card('Jane Example','jane.example@kwuk.com','07700900123'),
            BASE+'duplicate':card('Alex Example','alex.example@kwuk.com','07700900124')})
        order=[];stages=[]
        async def record(v):order.append((v['name'],list(r.reads)))
        async def scan(kind,stage,metrics,counts,errors):stages.append((stage,metrics))
        out,metrics=await collect('Real Estate','UK','UK',reader=r,enabled=['kw'],
            known_profile_urls={profile_key(BASE+'existing')},recent_urls={profile_key(BASE+'recent')},
            known_keys=person_keys('Alex Example','alex.example@kwuk.com','07700900124'),
            on_record=record,on_scan=scan)
        self.assertEqual([v['name'] for v in out],['Jane Example'])
        self.assertNotIn(BASE+'existing',r.reads);self.assertNotIn(BASE+'recent',r.reads)
        self.assertEqual(metrics['scan_metrics']['known_profile_skip:kw'],1)
        self.assertEqual(metrics['scan_metrics']['recent_profile_skip:kw'],1)
        self.assertEqual(metrics['pre_skipped_known_person']['kw'],1)
        self.assertEqual(order[0][0],'Jane Example');self.assertNotIn(BASE+'duplicate',order[0][1])
        self.assertTrue(any(stage=='links' for stage,_ in stages))
    async def test_shared_route_conflict_still_blocks_final_output(self):
        r=Reader({'https://kwuk.com/sitemap.xml':sitemap('jane','alex'),
            BASE+'jane':card('Jane Example','jane.example@kwuk.com','07700900123'),
            BASE+'alex':card('Alex Example','alex.example@kwuk.com','07700900123')})
        tentative=[]
        async def track(v):tentative.append(v['name'])
        out,m=await collect('Real Estate','UK','UK',reader=r,enabled=['kw'],on_record=track)
        self.assertEqual(out,[]);self.assertEqual(m['shared_route_conflicts'],2)
        self.assertEqual(tentative,['Jane Example'])
    async def test_budget_and_successful_history(self):
        r=Reader({'https://kwuk.com/sitemap.xml':sitemap('no-role','later'),BASE+'no-role':'<h1>No contact</h1>'})
        out,m=await collect('Real Estate','UK','UK',reader=r,enabled=['kw'],max_unknown_pages=1)
        self.assertEqual(out,[]);self.assertEqual(m['scan_metrics']['page_budget_reached:kw'],1)
        self.assertIn(profile_key(BASE+'no-role'),m['scanned_urls']);self.assertNotIn(BASE+'later',r.reads)
    def test_sitemap_recovery_only_literal_links(self):
        raw='<urlset><url><loc>'+BASE+'one</loc><lastmod>A & B</lastmod></url><url><loc>https://evil.invalid/agent/two</loc></url></urlset>'
        self.assertEqual(sitemap_locations(raw),[BASE+'one','https://evil.invalid/agent/two'])
        self.assertFalse(profile_key('https://evil.invalid/agent/two'))
        self.assertFalse(profile_key('https://exp.uk.com/agents/foo'))
        with self.assertRaises(ValueError):sitemap_locations('<!DOCTYPE x [<!ENTITY test "a">]><urlset/>')
    def test_candidate_seed_export_requires_current_exact_match_and_excludes_known(self):
        stamp=datetime.now(timezone.utc).isoformat()
        def r(name,url,proof='registration_and_name',at=stamp):
            return {'Niche':'Real Estate','Company Name':name,'Company Website':url,'Website evidence':proof,'Website checked UTC':at}
        rows=[r('Fresh Estate','https://fresh-estate.example'),r('Fresh Estate','https://fresh-estate.example'),
              r('Known Estate','https://known.example'),r('Uncertain','https://uncertain.example','name_only'),
              r('Restricted','https://exp.uk.com'),r('Stale','https://stale.example',at='2020-12-31T00:00:00Z')]
        self.assertEqual(candidate_seeds(rows,'Real Estate',exclusion_keys('Known Estate','https://known.example','','UK')),[['Fresh Estate','https://fresh-estate.example']])
