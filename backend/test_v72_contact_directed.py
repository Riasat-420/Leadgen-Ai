import unittest
from unittest.mock import AsyncMock,patch
from scrapers.site_crawler import canonical_contact_url,ordered_contact_links,contact_url_key,parse_page
from scrapers import providers
from research.contact_v6 import parse_nested,build_checks,contact_assess
from database import Lead
class V72Tests(unittest.IsolatedAsyncioTestCase):
    def test_no_product_or_locale_repeats(self):
        urls=["https://shop.example/pages/contact?display-currency=GBP","https://shop.example/pages/contact?display-currency=JPY","https://shop.example/products/contact-lens","https://shop.example/collections/our-team-shirts","https://shop.example/pages/our-team"]
        self.assertEqual(ordered_contact_links(urls,"shop.example"),["https://shop.example/pages/contact","https://shop.example/pages/our-team"])
        self.assertEqual(contact_url_key("https://shop.example/contact/"),contact_url_key("https://www.shop.example/contact?utm_source=abc"))
    async def test_no_duplicate_full_crawl(self):
        data={"pages":[{"url":"https://example.test/","text":"Agency"}],"people":[],"emails":[],"phones":[],"errors":[]}
        with patch.object(providers,"FIRECRAWL_LOCAL",True),patch.object(providers,"firecrawl_scrape",AsyncMock(return_value=data)),patch.object(providers,"crawl_website",AsyncMock()) as local:
            result=await providers.crawl_with_fallback("https://example.test/")
            self.assertTrue(result["pages"]);local.assert_not_awaited()
    async def test_provider_fallback_free(self):
        providers.SEARCH_COOLDOWN.clear()
        with patch.object(providers,"duckduckgo_search",AsyncMock(side_effect=RuntimeError)),patch.object(providers,"bing_rss_search",AsyncMock(return_value=[{"url":"https://example.test/"}])):
            a=await providers.public_search("example",2);self.assertEqual(a["provider"],"bing_rss")
        providers.SEARCH_COOLDOWN.clear()
    def test_individual_nested_profile(self):
        html="<h2>Nested York</h2><h1>The modern estate agent</h1><h2>Get in touch</h2><p>jane.sample@nested.com — 01904 123456</p><p>Jane Sample - Area Partner | Nested</p><p>I run my own area and 100% of my pay is based on sales.</p>"
        r=parse_nested(html,"https://nested.com/york");self.assertIsNotNone(r);self.assertEqual(r["decision_maker_phone"],"01904123456");self.assertFalse(r["business_phone"])
        l=Lead(business_name=r["business_name"],city="York",country="UK",website=r["website"],category="Real Estate",decision_maker_name=r["name"],decision_maker_title=r["decision_maker_title"],decision_maker_email=r["decision_maker_email"],decision_maker_phone=r["decision_maker_phone"])
        c=build_checks(r,"Real Estate","UK","UK");self.assertEqual(contact_assess(l,c)["status"],"contact_qualified")
        c["source_adapter"]="kw";self.assertEqual(contact_assess(l,c)["status"],"needs_review")
        self.assertIsNone(parse_nested(html.replace("jane.sample@nested.com","help@nested.com"),"https://nested.com/york"))
