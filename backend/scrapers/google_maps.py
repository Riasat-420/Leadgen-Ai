"""
Google Maps Lead Scraper
Uses Playwright (headless Chromium) to search Google Maps and extract
business information. Crawls linked websites after saving each listing.
"""
import asyncio
import random
import re
import datetime
import json
from typing import Optional
from urllib.parse import quote, urlsplit, unquote

from playwright.async_api import async_playwright, Page

from database import SessionLocal, Lead, ScrapeJob
from config import SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX, SCRAPE_PROXY
from scrapers.site_crawler import normalise_phone
from scrapers.providers import crawl_with_fallback
from research.pipeline import enrich_lead
from research.qualification import host, phone, UK, explicit_non_uk_address


# Prevent a broad national query from returning location-biased overseas listings.
# Search explicit regional cities rather than spoofing GPS or using paid providers.
_UK_WIDE = {"uk", "gb", "united kingdom", "nationwide", "all uk"}
_ENGLISH_CITIES = ("York", "Bristol", "Leeds", "Newcastle upon Tyne", "Nottingham",
                   "Norwich", "Exeter", "Southampton", "Reading", "Manchester", "Liverpool", "Birmingham")
_UK_REGIONAL_CITIES = {
    "england": _ENGLISH_CITIES,
    "scotland": ("Glasgow","Edinburgh","Aberdeen","Dundee"),
    "wales": ("Cardiff","Swansea","Newport","Wrexham"),
    "northern ireland": ("Belfast","Derry","Lisburn","Newry"),
}

def maps_search_locations(query, city, country, mode):
    scope=(city or "").strip().lower()
    region=(country or "").strip().lower()
    if mode=="qualified" and region in UK:
        if scope in _UK_WIDE or scope in _UK_REGIONAL_CITIES:
            cities=_UK_REGIONAL_CITIES.get(scope) or _UK_REGIONAL_CITIES.get(region)
            if cities is None:
                cities=tuple(_ENGLISH_CITIES[:8])+("Edinburgh","Glasgow","Cardiff","Belfast")
            base=re.sub(r"\s+in\s+"+re.escape(city.strip())+r"\s*$", "", query, flags=re.I)
            return [f"{base} in {name}, United Kingdom" for name in cities]
    return [query + (", " + country if country and country != "Unknown" else "")]

def qualified_discovery_reason(data, country, domains, numbers):
    """Exclude definite foreign places and repeat business routes before research.
    Unknown addresses are retained for the strict evidence gate, never qualified.
    """
    if (country or "").strip().lower() in UK and explicit_non_uk_address(data.get("address")):
        return "non_uk"
    domain=host(data.get("website"))
    number=phone(data.get("phone"),country or "")
    if (domain and domain in domains) or (number and number in numbers):
        return "duplicate"
    return ""

async def crawl_website(url, *, max_pages=5):
    """Compatibility hook plus provider-aware website crawler."""
    return await crawl_with_fallback(url,max_pages=max_pages)

async def _job_allows_work(db, job_id: int) -> bool:
    """Cooperatively pause or stop a running scrape job."""
    while True:
        db.expire_all()
        current = db.query(ScrapeJob).filter(ScrapeJob.id == job_id).first()
        if not current or current.status in {"cancelled", "cancel_requested"}:
            return False
        if current.status != "paused":
            return True
        await asyncio.sleep(1)


async def _extract_business_details(page: Page, city: str, category: str, country: str) -> Optional[dict]:
    """Extract business details from the currently open Google Maps side panel."""
    try:
        await asyncio.sleep(random.uniform(1.0, 2.0))

        # ── Business name ─────────────────────────────────
        name = ""
        for sel in ['h1.DUwDvf', 'h1[class*="fontHeadlineLarge"]', 'h1']:
            el = await page.query_selector(sel)
            if el:
                name = (await el.inner_text()).strip()
                if name:
                    break
        if not name:
            return None

        # ── Category ──────────────────────────────────────
        detected_category = category
        for sel in ['button[jsaction*="category"]', 'button.DkEaL',
                    'div[class*="fontBodyMedium"] button']:
            el = await page.query_selector(sel)
            if el:
                txt = (await el.inner_text()).strip()
                if txt and len(txt) < 60:
                    detected_category = txt
                    break

        # ── Rating ────────────────────────────────────────
        rating = None
        for sel in ['div.F7nice > span > span[aria-hidden]',
                    'span.ceNzKf', 'span[aria-hidden="true"]']:
            el = await page.query_selector(sel)
            if el:
                try:
                    rating = float((await el.inner_text()).strip().replace(',', '.'))
                    if 0 < rating <= 5:
                        break
                    rating = None
                except Exception:
                    pass

        # ── Review count ──────────────────────────────────
        review_count = None
        el = await page.query_selector('span[aria-label*="review"]')
        if el:
            label = await el.get_attribute('aria-label') or ""
            nums = re.findall(r'[\d,]+', label)
            if nums:
                review_count = int(nums[0].replace(',', ''))

        # ── Address ───────────────────────────────────────
        address = ""
        el = await page.query_selector('button[data-item-id="address"]')
        if el:
            address = (await el.inner_text()).strip()
        if not address:
            el = await page.query_selector('[data-tooltip="Copy address"]')
            if el:
                address = (await el.inner_text()).strip()

        # ── Phone ─────────────────────────────────────────
        phone = ""
        for sel in ['button[data-item-id*="phone:tel"]',
                    'button[data-tooltip="Copy phone number"]']:
            el = await page.query_selector(sel)
            if el:
                phone = (await el.inner_text()).strip()
                if phone:
                    break

        # ── Website ───────────────────────────────────────
        website = ""
        el = await page.query_selector('a[data-item-id="authority"]')
        if el:
            website = await el.get_attribute('href') or ""
        if not website:
            el = await page.query_selector('a[data-tooltip="Open website"]')
            if el:
                website = await el.get_attribute('href') or ""

        # ── Maps URL ──────────────────────────────────────
        maps_url = page.url

        # ── Email (from website crawl) ──────────────────────
        return {
            "business_name": name,
            "category": category,
            "research_checks": json.dumps({"discovery_category":detected_category}),
            "phone": normalise_phone(phone, country) or None,
            "email": None,
            "website": website or None,
            "address": address or None,
            "city": city,
            "country": country,
            "google_rating": rating,
            "review_count": review_count,
            "maps_url": maps_url,
            "has_website": bool(website and website.startswith("http")),
            "source": "google_maps",
        }

    except Exception as e:
        print(f"[Scraper] extract error: {e}")
        return None


def _save_lead(db, data):
    data.setdefault('research_status', 'researching')
    data.setdefault('status', 'researching')
    # Do not collapse different branches merely because they share an email.
    existing = db.query(Lead).filter_by(maps_url=data.get('maps_url')).first() if data.get('maps_url') else None
    if not existing:
        existing = db.query(Lead).filter_by(business_name=data['business_name'], city=data['city'], address=data.get('address')).first()
    if existing:
        for field in ('phone', 'website', 'email', 'address'):
            if not getattr(existing, field) and data.get(field): setattr(existing, field, data[field])
        db.commit()
        return existing, False
    lead = Lead(**data)
    db.add(lead)
    db.commit()
    return lead, True


async def scrape_google_maps(query, city, category, country, job_id, max_results=30, mode='qualified'):
    db = SessionLocal()
    job = db.get(ScrapeJob, job_id)
    scraped_count = 0
    new_count = db.query(Lead).filter_by(scrape_job_id=job_id).count()
    research_queue = []
    foreign_skipped = duplicate_skipped = attempted_count = 0
    raw_limit = min(800, max_results * 4) if mode == 'qualified' else max_results
    try:
        if not job or not await _job_allows_work(db, job_id): return
        job.status = 'running'
        job.started_at = job.started_at or datetime.datetime.utcnow()
        job.error_message = None
        db.commit()
        async with async_playwright() as pw:
            launch_options = {'headless': True, 'args': ['--no-sandbox']}
            if SCRAPE_PROXY:
                parts = urlsplit(SCRAPE_PROXY)
                server = f'{parts.scheme}://{parts.hostname}' + (f':{parts.port}' if parts.port else '')
                proxy_config = {'server': server}
                if parts.username:
                    proxy_config['username'] = unquote(parts.username)
                if parts.password:
                    proxy_config['password'] = unquote(parts.password)
                launch_options['proxy'] = proxy_config
            browser = await pw.chromium.launch(**launch_options)
            try:
                ctx = await browser.new_context(locale='en-GB', timezone_id='Europe/London' if (country or '').strip().lower() in UK else 'UTC', viewport={'width':1366,'height':900})
                page = await ctx.new_page()
                locations=maps_search_locations(query,city,country,mode)
                # Bound both queries and page visits. Filtered records do not use
                # the eligible-candidate budget, but an empty feed ends safely.
                scan_limit=min(1200,raw_limit*2) if mode=='qualified' else raw_limit
                scope_limit=min(100,max(20,(scan_limit+len(locations)-1)//len(locations))) if len(locations)>1 else scan_limit
                urls = []
                failed_scopes=0
                for location in locations:
                    if len(urls)>=scan_limit: break
                    if not await _job_allows_work(db,job_id): return
                    try:
                        await page.goto('https://www.google.com/maps/search/' + quote(location, safe='') + '/?hl=en', wait_until='domcontentloaded', timeout=45000)
                        for label in ('Reject all', 'Accept all', 'I agree'):
                            btn = page.get_by_role('button', name=label, exact=True).first
                            if await btn.is_visible():
                                await btn.click()
                                break
                        await page.wait_for_selector('[role="feed"], h1.DUwDvf',timeout=25000)
                    except Exception as exc:
                        if '/sorry/' in page.url or await page.locator('form[action*="/sorry/"], form#captcha-form').count():
                            raise RuntimeError('Google Maps presented an access challenge; the batch stopped without bypassing it.') from exc
                        failed_scopes+=1
                        continue
                    # Retain distinct listing URLs without claiming each is UK
                    # or unique until its detail page is examined.
                    scope_urls=[]
                    idle=0
                    for _ in range(scope_limit+10):
                        if not await _job_allows_work(db,job_id): return
                        batch = await page.locator('[role="feed"] a[href*="/maps/place/"]').evaluate_all('(links) => links.map(a => a.href)')
                        before=len(scope_urls)
                        scope_urls=list(dict.fromkeys(scope_urls+batch))
                        if len(scope_urls)>=scope_limit: break
                        feed=page.locator('[role="feed"]').first
                        if not await feed.count():
                            if '/maps/place/' in page.url: scope_urls=[page.url]
                            break
                        idle=idle+1 if len(scope_urls)==before else 0
                        if idle>=4: break
                        await feed.evaluate('(el) => el.scrollBy(0, el.scrollHeight)')
                        await asyncio.sleep(1.5)
                    urls=list(dict.fromkeys(urls+scope_urls[:scope_limit]))[:scan_limit]
                if not urls and failed_scopes:
                    raise RuntimeError('Google Maps did not load listings. Check network access, consent or a Google challenge; no results were fabricated.')
                if not urls: raise RuntimeError('Google Maps returned no place listings for this search.')
                detail = await ctx.new_page()
                errors = 0
                known_domains=set()
                known_numbers=set()
                if mode=='qualified':
                    for w,p in db.query(Lead.website,Lead.phone).all():
                        if host(w): known_domains.add(host(w))
                        if phone(p,country): known_numbers.add(phone(p,country))
                for href in urls[:scan_limit]:
                    if not await _job_allows_work(db, job_id): return
                    if new_count>=raw_limit: break
                    attempted_count+=1
                    try:
                        if attempted_count>1:
                            await asyncio.sleep(random.uniform(SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX))
                        await detail.goto(href, wait_until='domcontentloaded', timeout=30000)
                        await detail.wait_for_selector('h1.DUwDvf', timeout=15000)
                        data = await _extract_business_details(detail, city, category, country)
                        if not data: errors += 1; continue
                        scraped_count += 1
                        data['scrape_job_id'] = job_id
                        if mode == 'qualified':
                            reason=qualified_discovery_reason(data,country,known_domains,known_numbers)
                            if reason:
                                if reason=='non_uk': foreign_skipped+=1
                                else: duplicate_skipped+=1
                                continue
                        lead, is_new = _save_lead(db, data)
                        new_count += int(is_new)
                        if mode=='qualified':
                            domain=host(data.get('website')); number=phone(data.get('phone'),country)
                            if domain: known_domains.add(domain)
                            if number: known_numbers.add(number)
                        if lead.scrape_job_id == job_id and (is_new or lead.research_status != 'completed'):
                            research_queue.append(lead.id)
                    except Exception as exc:
                        db.rollback()
                        if '/sorry/' in detail.url or await detail.locator('form[action*="/sorry/"], form#captcha-form').count():
                            raise RuntimeError('Google Maps presented an access challenge; the batch stopped without bypassing it.') from exc
                        errors += 1
                        print('[Scraper] Extract failed:',type(exc).__name__)
                    finally:
                        job=db.get(ScrapeJob,job_id)
                        if job and job.status!='cancelled':
                            job.leads_scraped,job.leads_found=scraped_count,(0 if mode=='qualified' else new_count)
                            job.progress=min(50,10+40*attempted_count/max(len(urls),1))
                            payload=json.loads(job.task_payload or '{}')
                            payload.update({"foreign_skipped":foreign_skipped,"duplicate_skipped":duplicate_skipped,
                                            "eligible_candidates":new_count,"search_scopes":len(locations)})
                            job.task_payload=json.dumps(payload)
                            db.commit()
                if not scraped_count: raise RuntimeError('Place pages were found but could not be read. Check Google access and retry.')
                research_queue = list(dict.fromkeys(research_queue + [x.id for x in db.query(Lead).filter_by(scrape_job_id=job_id).all() if x.research_status != 'completed']))
                semaphore = asyncio.Semaphore(3)
                research_done = 0

                async def enrich_one(lead_id):
                    nonlocal research_done
                    async with semaphore:
                        while True:
                            with SessionLocal() as state_db:
                                state_job = state_db.get(ScrapeJob, job_id)
                                if not state_job or state_job.status in {'cancelled', 'cancel_requested'}:
                                    return
                                paused = state_job.status == 'paused'
                            if not paused:
                                break
                            await asyncio.sleep(1)
                        try:
                            with SessionLocal() as research_db:
                                research_lead = research_db.get(Lead, lead_id)
                                if research_lead and research_lead.research_status != 'completed':
                                    await enrich_lead(research_lead, research_db, website_crawler=crawl_website,
                                                      qualified_mode=(mode == 'qualified'))
                            research_done += 1
                            with SessionLocal() as progress_db:
                                current = progress_db.get(ScrapeJob, job_id)
                                if current and current.status != 'cancelled':
                                    if mode == 'qualified':
                                        current.leads_found=progress_db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed',qualification_status='qualified').count()
                                    current.progress = min(95, 50 + 45 * research_done / max(len(research_queue), 1))
                                    progress_db.commit()
                        except Exception as exc:
                            print('[Scraper] Research failed:', type(exc).__name__)

                for offset in range(0,len(research_queue),3):
                    if not await _job_allows_work(db,job_id): return
                    if mode == 'qualified':
                        qualified_so_far=db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed',qualification_status='qualified').count()
                        if qualified_so_far >= max_results: break
                        chunk=research_queue[offset:offset+min(3,max_results-qualified_so_far)]
                        # Avoid skipping candidates when only one or two slots remain:
                        # the final chunk is checked one by one below.
                        if len(chunk)<3:
                            for lid in research_queue[offset:]:
                                if db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed',qualification_status='qualified').count()>=max_results: break
                                await enrich_one(lid)
                            break
                    else: chunk=research_queue[offset:offset+3]
                    await asyncio.gather(*(enrich_one(lid) for lid in chunk))
                db.expire_all()
                job = db.get(ScrapeJob, job_id)
                if job.status != 'cancelled':
                    job.status, job.progress = 'completed', 100
                    batch_query = db.query(Lead).filter_by(scrape_job_id=job_id)
                    new_count = batch_query.count()
                    qualified_count = batch_query.filter_by(qualification_status='qualified',research_status='completed').count()
                    payload = json.loads(job.task_payload or '{}')
                    payload['qualified_count'] = qualified_count
                    job.task_payload = json.dumps(payload)
                    job.leads_scraped, job.leads_found = scraped_count, qualified_count if mode == 'qualified' else new_count
                    messages=[]
                    if mode=='qualified' and qualified_count<max_results: messages.append(f'Qualified {qualified_count} of {max_results} requested; incomplete candidates retained for review.')
                    if foreign_skipped: messages.append(f'{foreign_skipped} definite non-UK listings skipped before research.')
                    if duplicate_skipped: messages.append(f'{duplicate_skipped} duplicate business routes skipped before research.')
                    if errors: messages.append(f'{errors} place pages could not be extracted.')
                    job.error_message = ' '.join(messages) or None
                    job.completed_at = datetime.datetime.utcnow()
                    db.commit()
            finally:
                await browser.close()
    except Exception as exc:
        db.rollback()
        job = db.get(ScrapeJob, job_id)
        if job and job.status != 'cancelled':
            job.status = 'failed'
            job.error_message = str(exc) or type(exc).__name__
            job.completed_at = datetime.datetime.utcnow()
            db.commit()
    finally:
        db.close()
