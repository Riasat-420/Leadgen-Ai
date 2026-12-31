"""Provider registry for public research and website enrichment.

Providers return a common shape so Apify, Firecrawl, and local open-source
scrapers can be swapped without changing the lead database or Gemini prompts.
"""
import httpx
import asyncio
import random
import time
from xml.etree import ElementTree
from bs4 import BeautifulSoup
from urllib.parse import quote, urlsplit
from config import FIRECRAWL_API_KEY, FIRECRAWL_BASE_URL, FIRECRAWL_LOCAL, SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX, SCRAPE_PROXY
from scrapers.site_crawler import crawl_website, parse_page, public_url, contact_link_priority, canonical_contact_url, contact_url_key, ordered_contact_links
from scrapers.estate_agents import clean_url
from research.research_cache import CACHE



def provider_status() -> list[dict]:
    from scrapers.jobspy_adapter import available as jobspy_available
    from database import get_setting
    apify_configured = bool(get_setting("apify_default_connection", "")) or bool(__import__('os').getenv("APIFY_API_TOKEN", ""))
    return [
        {"id": "apify", "enabled": apify_configured,
         "kind": "optional_paid", "capabilities": ["maps", "search", "actors"]},
        {"id": "firecrawl", "enabled": bool(FIRECRAWL_API_KEY) or FIRECRAWL_LOCAL,
         "kind": "local" if FIRECRAWL_LOCAL else "optional_paid" if FIRECRAWL_API_KEY else "local_fallback",
         "capabilities": ["website_extract"] + (["search"] if FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL else [])},
        {"id": "local", "enabled": True, "kind": "open_source",
         "capabilities": ["maps", "website_extract", "html", "structured_data"]},
        {"id": "jobspy", "enabled": jobspy_available(), "kind": "open_source",
         "capabilities": ["linkedin_jobs", "indeed_jobs", "glassdoor_jobs", "public_job_boards"]},
    ]


async def firecrawl_scrape(url: str, *, max_pages: int=5, request_timeout: float=8) -> dict:
    if not FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL:
        raise RuntimeError("FIRECRAWL_API_KEY is not configured")
    headers = {"Content-Type": "application/json"}
    if FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL:
        headers["Authorization"] = f"Bearer {FIRECRAWL_API_KEY}"
    payload = {"url": url, "formats": ["markdown", "html"], "onlyMainContent": False}
    async with httpx.AsyncClient(timeout=request_timeout,
                                 proxy=(SCRAPE_PROXY or None) if not FIRECRAWL_LOCAL else None) as client:
        route = "/v2/scrape" if FIRECRAWL_LOCAL else "/v1/scrape"
        async def scrape_page(target: str):
            await public_url(target)
            response = await client.post(f"{FIRECRAWL_BASE_URL}{route}", headers=headers,
                                         json={**payload, "url": target})
            response.raise_for_status()
            body = response.json()
            return body.get("data", body)

        first = await scrape_page(url)
        first_html = first.get("html", "") or ""
        first_parsed = parse_page(first_html, url) if first_html else {
            "emails": [], "phones": [], "socials": [], "people": [], "links": [],
            "title": "", "description": "", "text": "", "has_contact_form": False,
        }
        domain = (urlsplit(url).hostname or "").removeprefix("www.").lower()
        targets = []
        visited = [url]
        errors = []
        def discover(parsed):
            targets[:]=ordered_contact_links(parsed.get('links',[])+targets,domain,visited)
        discover(first_parsed)
        pages = [(url, first, first_parsed)]
        while targets and len(visited) < max(1,min(max_pages,6)):
            if any(p.get('email') and p.get('work_phone') for _,_,pg in pages for p in pg.get('people',[])) and any(pg.get('business_emails') for _,_,pg in pages) and any(pg.get('business_phones') for _,_,pg in pages):break
            target=targets.pop(0)
            visited.append(target)
            await asyncio.sleep(random.uniform(SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX))
            try:
                data = await scrape_page(target)
                html = data.get("html", "") or ""
                if html:
                    parsed_page=parse_page(html, target)
                    pages.append((target, data, parsed_page))
                    discover(parsed_page)
            except Exception as exc:
                status=getattr(getattr(exc,'response',None),'status_code',None)
                errors.append({"url":target,"error":f'HTTP_{status}' if status else type(exc).__name__})
                if status in (401,403,429):break
    parsed = first_parsed
    for _, _, page in pages[1:]:
        for key in ("emails", "phones", "socials", "people"):
            parsed[key].extend(value for value in page[key] if value not in parsed[key])
    page_records = []
    for target, data, page in pages:
        page_records.append({"url": target, **{key: value for key, value in page.items() if key != "links"}})
    return {"provider": "firecrawl", "status": "completed", "url": url,
            "pages": page_records,
            **{key: parsed.get(key, []) for key in ("emails", "phones", "socials", "people")},
            "markdown": first.get("markdown", ""), "html": first_html,
            "metadata": first.get("metadata", {}), "errors": errors}


async def firecrawl_search(query: str, limit: int = 10) -> list[dict]:
    if FIRECRAWL_LOCAL:
        raise RuntimeError("Firecrawl Local does not provide its own search index; use the free public-search provider")
    if not FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL:
        raise RuntimeError("FIRECRAWL_API_KEY is not configured")
    headers = {"Content-Type": "application/json"}
    if FIRECRAWL_API_KEY:
        headers["Authorization"] = f"Bearer {FIRECRAWL_API_KEY}"
    async with httpx.AsyncClient(timeout=15, proxy=SCRAPE_PROXY or None) as client:
        response = await client.post(f"{FIRECRAWL_BASE_URL}/v1/search", headers=headers,
                                     json={"query": query, "limit": min(limit, 100)})
        response.raise_for_status()
        data = response.json()
    return data.get("data", data.get("results", [])) or []


async def duckduckgo_search(query: str, limit: int = 10) -> list[dict]:
    """Small public-search fallback used when cloud search is unavailable.

    This reads DuckDuckGo's public HTML results only. It does not log in to or
    bypass LinkedIn, Indeed, Glassdoor, or social-media access controls.
    """
    url = "https://html.duckduckgo.com/html/?q=" + quote(query)
    async with httpx.AsyncClient(timeout=5, follow_redirects=True, proxy=SCRAPE_PROXY or None,
                                 headers={"User-Agent": "LeadGen-AI research bot/1.0"}) as client:
        response = await client.get(url)
        response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")
    results = []
    for item in soup.select(".result")[:limit]:
        anchor = item.select_one(".result__a")
        snippet = item.select_one(".result__snippet")
        if not anchor:
            continue
        results.append({
            "title": anchor.get_text(" ", strip=True),
            "url": clean_url(anchor.get("href")),
            "snippet": snippet.get_text(" ", strip=True) if snippet else "",
        })
    return [r for r in results if r.get('url')]


SEARCH_COOLDOWN={}
async def bing_rss_search(query,limit=10):
    async with httpx.AsyncClient(timeout=7,follow_redirects=False,headers={'User-Agent':'LeadGen-AI public research/1.0'}) as client:
        r=await client.get('https://www.bing.com/search',params={'q':query,'format':'rss'})
        r.raise_for_status()
        if len(r.content)>1_000_000:raise ValueError('Search response too large')
    root=ElementTree.fromstring(r.content)
    return [{'title':x.findtext('title') or '', 'url':clean_url(x.findtext('link')), 'snippet':x.findtext('description') or ''} for x in root.findall('./channel/item')[:limit] if clean_url(x.findtext('link'))]

async def public_search(query: str, limit: int = 10) -> dict:
    """Use free public search with circuit breaker, never paid fallback."""
    errors=[]
    for provider,fn,site in [('duckduckgo',duckduckgo_search,'https://html.duckduckgo.com'),('bing_rss',bing_rss_search,'https://www.bing.com')]:
        if SEARCH_COOLDOWN.get(provider,0)>time.monotonic():
            errors.append({'provider':provider,'error':'cooldown'});continue
        try:
            await CACHE.rate_limit(site,1.1)
            results=await asyncio.wait_for(fn(query,limit),timeout=9)
            if results:return {'provider':provider,'results':results,'errors':errors}
            errors.append({'provider':provider,'error':'no_results'})
        except Exception as exc:
            SEARCH_COOLDOWN[provider]=time.monotonic()+60
            errors.append({'provider':provider,'error':type(exc).__name__})
    return {'provider':None,'results':[],'errors':errors}


async def crawl_with_fallback(url: str, *, max_pages=5) -> dict:
    """One bounded contact plan, not two full duplicate crawls. Paid API is never implicit."""
    errors=[]
    if FIRECRAWL_LOCAL:
        try:
            result=await asyncio.wait_for(firecrawl_scrape(url,max_pages=max_pages,request_timeout=6),timeout=25)
            # Once Firecrawl returned usable HTML evidence, do not repeat the whole site.
            if any(p.get('text') or p.get('emails') or p.get('phones') or p.get('people') for p in result.get('pages',[])):
                result['status']='partial' if result.get('errors') else 'completed'
                return result
        except Exception as exc:
            errors.append({'provider':'firecrawl','error':type(exc).__name__})
            status=getattr(getattr(exc,'response',None),'status_code',None)
            if status in (401,403,429):
                return {'provider':'firecrawl','status':'failed','pages':[],'people':[],'emails':[],'phones':[],'socials':[],'errors':errors}
    local=await crawl_website(url,max_pages=max_pages,budget=28 if max_pages>1 else 10)
    local['provider']='local';local['fallback_errors']=errors
    return local
