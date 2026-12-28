"""
Google Maps Lead Scraper
Uses Playwright (headless Chromium) to search Google Maps and extract
business information. Crawls linked websites after saving each listing.
"""
import asyncio
import random
import re
import datetime
from typing import Optional
from urllib.parse import quote, urlsplit, unquote

from playwright.async_api import async_playwright, Page

from database import SessionLocal, Lead, ScrapeJob
from config import SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX, SCRAPE_PROXY
from scrapers.site_crawler import normalise_phone
from scrapers.providers import crawl_with_fallback
from research.pipeline import enrich_lead


async def crawl_website(url):
    """Compatibility hook plus provider-aware website crawler."""
    return await crawl_with_fallback(url)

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
            "category": detected_category,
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
                ctx = await browser.new_context(locale='en-GB', viewport={'width':1366,'height':900})
                page = await ctx.new_page()
                location = query + (', ' + country if country and country != 'Unknown' else '')
                await page.goto('https://www.google.com/maps/search/' + quote(location, safe='') + '/?hl=en', wait_until='domcontentloaded', timeout=45000)
                for label in ('Reject all', 'Accept all', 'I agree'):
                    btn = page.get_by_role('button', name=label, exact=True).first
                    if await btn.is_visible():
                        await btn.click()
                        break
                try:
                    await page.wait_for_selector('[role="feed"], h1.DUwDvf', timeout=25000)
                except Exception as exc:
                    raise RuntimeError('Google Maps did not load listings. Check network access, consent or a Google challenge; no results were fabricated.') from exc
                urls = []
                idle = 0
                # Bound discovery even when every listing lacks a phone or the feed is empty.
                for _ in range(max_results + 10):
                    if not await _job_allows_work(db, job_id): return
                    batch = await page.locator('[role="feed"] a[href*="/maps/place/"]').evaluate_all('(links) => links.map(a => a.href)')
                    before = len(urls)
                    urls = list(dict.fromkeys(urls + batch))
                    if len(urls) >= max_results: break
                    feed = page.locator('[role="feed"]').first
                    if not await feed.count():
                        if '/maps/place/' in page.url: urls = [page.url]
                        break
                    idle = idle + 1 if len(urls) == before else 0
                    if idle >= 4: break
                    await feed.evaluate('(el) => el.scrollBy(0, el.scrollHeight)')
                    await asyncio.sleep(1.5)
                if not urls: raise RuntimeError('Google Maps returned no place listings for this search.')
                detail = await ctx.new_page()
                errors = 0
                for href in urls[:max_results]:
                    if not await _job_allows_work(db, job_id): return
                    try:
                        if scraped_count:
                            await asyncio.sleep(random.uniform(SCRAPE_DELAY_MIN, SCRAPE_DELAY_MAX))
                        await detail.goto(href, wait_until='domcontentloaded', timeout=30000)
                        await detail.wait_for_selector('h1.DUwDvf', timeout=15000)
                        data = await _extract_business_details(detail, city, category, country)
                        if not data: errors += 1; continue
                        data['scrape_job_id'] = job_id
                        lead, is_new = _save_lead(db, data)
                        scraped_count += 1
                        new_count += int(is_new)
                        # Keep the listing hidden from the feed until research completes.
                        job = db.get(ScrapeJob, job_id)
                        job.leads_scraped, job.leads_found = scraped_count, new_count
                        job.progress = min(50, 10 + 40 * scraped_count / len(urls[:max_results]))
                        db.commit()
                        if is_new or lead.research_status != 'completed':
                            research_queue.append(lead.id)
                        if not await _job_allows_work(db, job_id): return
                    except Exception as exc:
                        db.rollback()
                        errors += 1
                        print('[Scraper] Listing failed:', type(exc).__name__)
                if not scraped_count: raise RuntimeError('Place pages were found but could not be read. Check Google access and retry.')
                research_queue = list(dict.fromkeys(research_queue))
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
                                    current.progress = min(95, 50 + 45 * research_done / max(len(research_queue), 1))
                                    progress_db.commit()
                        except Exception as exc:
                            print('[Scraper] Research failed:', type(exc).__name__)

                await asyncio.gather(*(enrich_one(lead_id) for lead_id in research_queue))
                db.expire_all()
                job = db.get(ScrapeJob, job_id)
                if job.status != 'cancelled':
                    job.status, job.progress = 'completed', 100
                    batch_query = db.query(Lead).filter_by(scrape_job_id=job_id)
                    new_count = batch_query.count()
                    qualified_count = batch_query.filter(Lead.qualification_status == 'qualified').count()
                    payload = json.loads(job.task_payload or '{}')
                    payload['qualified_count'] = qualified_count
                    job.task_payload = json.dumps(payload)
                    job.leads_scraped, job.leads_found = scraped_count, new_count
                    job.error_message = f'{errors} place pages could not be extracted; saved listings retained.' if errors else None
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
