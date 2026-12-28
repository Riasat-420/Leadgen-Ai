"""Enrich ODS practices from NHS profiles and their linked official websites."""
import asyncio
import datetime
import json
import re
from urllib.parse import urlsplit
import httpx
from bs4 import BeautifulSoup
from database import SessionLocal, Lead, ScrapeJob
from scrapers.nhs_directory import active, export_job
from scrapers.site_crawler import crawl_website, apply_crawl, public_url


async def enrich(job_id):
    with SessionLocal() as db:
        ids = [i for i, in db.query(Lead.id).filter_by(scrape_job_id=job_id)]
        job = db.get(ScrapeJob, job_id)
        if job.status == 'cancelled':
            return
        job.status = 'running'
        job.progress = 0
        payload = json.loads(job.task_payload)
        payload['enrichment'] = 'running'
        job.task_payload = json.dumps(payload)
        db.commit()
    gate = asyncio.Semaphore(8)
    hosts = {}
    done = 0
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        async def one(lead_id):
            nonlocal done
            async with gate:
                if not await active(job_id):
                    return
                with SessionLocal() as db:
                    lead = db.get(Lead, lead_id)
                    name, category = lead.business_name, lead.category
                    code = json.loads(lead.research_checks)['directory']['ods_code']
                    postcode = lead.address.rsplit(', ', 1)[-1]
                slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
                service = 'dentist' if category == 'Dental practice' else 'gp-surgery'
                url = f'https://www.nhs.uk/services/{service}/{slug}/{code}/contact-details-and-opening-times'
                website, email, result, error = '', '', None, ''
                try:
                    target = url
                    for _ in range(5):
                        response = await client.get(target)
                        if response.is_redirect:
                            from urllib.parse import urljoin
                            target = urljoin(target, response.headers['location'])
                            if urlsplit(target).hostname != 'www.nhs.uk':
                                raise ValueError('Unexpected NHS redirect')
                            continue
                        response.raise_for_status()
                        break
                    soup = BeautifulSoup(response.text, 'lxml')
                    main = soup.select_one('main') or soup
                    # Require the practice postcode on the NHS page before linking a website.
                    if re.sub(r'\s', '', postcode).casefold() not in re.sub(r'\s', '', main.get_text()).casefold():
                        raise ValueError('NHS profile postcode mismatch')
                    for a in main.select('a[href]'):
                        label = a.get_text(' ', strip=True).lower()
                        href = a['href']
                        if 'visit' in label and 'website' in label and href.startswith(('http://', 'https://')):
                            website = href
                        if href.startswith('mailto:'):
                            email = href[7:].split('?')[0]
                    if website:
                        host = (urlsplit(website).hostname or '').removeprefix('www.')
                        lock = hosts.setdefault(host, asyncio.Semaphore(1))
                        async with lock:
                            result = await crawl_website(website, max_pages=6, budget=25)
                except Exception as exc:
                    error = type(exc).__name__ + ': ' + str(exc)[:180]
                with SessionLocal() as db:
                    job = db.get(ScrapeJob, job_id)
                    if job.status in ('cancelled', 'cancel_requested'):
                        return
                    lead = db.get(Lead, lead_id)
                    checks = json.loads(lead.research_checks or '{}')
                    checks['nhs_profile'] = {'url':url, 'status':'failed' if error else 'matched', 'error':error}
                    if not error:
                        lead.source_urls = '\n'.join(dict.fromkeys((lead.source_urls or '').splitlines()+[url]))
                    if website:
                        lead.website, lead.has_website = website, True
                    if email:
                        lead.email = email
                    if result:
                        apply_crawl(lead, result)
                        # Only structured Person + management role evidence from the existing crawler.
                        person = next((p for p in result['people'] if
                            re.search(r'\b(partner|practice manager|business manager|owner|director)\b',p.get('title',''),re.I)),None)
                        if person:
                            lead.decision_maker_name = person['name']
                            lead.decision_maker_title = person['title']
                            checks['decision_maker'] = {'status':'confirmed_on_website', 'source':person['source'],
                                                       'name':person['name'], 'title':person['title']}
                        else:
                            lead.decision_maker_name = lead.decision_maker_title = None
                        checks['website'] = {'status':result['status'],'pages':len(result['pages'])}
                        descriptions = [p['description'] for p in result['pages'] if p.get('description')]
                        if descriptions:
                            lead.notes = lead.notes.split('\nPractice website describes its services as:')[0] + '\nPractice website describes its services as: ' + descriptions[0][:650]
                    qualified = bool(lead.decision_maker_name and lead.decision_maker_title and lead.phone and result and result['pages'])
                    lead.qualification_status = 'qualified' if qualified else 'needs_review'
                    lead.qualification_reason = ('Named management role on official practice website; practice phone available.'
                                                if qualified else 'Practice record and contact research complete; named management role still needs confirmation.')
                    lead.hiring_status = 'Unknown'
                    checks['hiring_signals'] = {'status':'not_verified'}
                    lead.research_checks = json.dumps(checks)
                    lead.research_completed_at = datetime.datetime.utcnow()
                    done += 1
                    job.progress = round(100*done/max(len(ids),1),1)
                    db.commit()
        await asyncio.gather(*(one(i) for i in ids))
    with SessionLocal() as db:
        job = db.get(ScrapeJob,job_id)
        if job.status not in ('cancelled','cancel_requested'):
            job.status, job.progress = 'completed', 100
            job.completed_at = datetime.datetime.utcnow()
            leads = db.query(Lead).filter_by(scrape_job_id=job_id).all()
            job.leads_found = len(leads)
            payload = json.loads(job.task_payload)
            payload.update(enrichment='completed', websites=sum(bool(l.website) for l in leads),
                           emails=sum(bool(l.email) for l in leads), phones=sum(bool(l.phone) for l in leads),
                           qualified=sum(l.qualification_status=='qualified' for l in leads),
                           qualified_count=sum(l.qualification_status=='qualified' for l in leads))
            job.task_payload = json.dumps(payload)
            db.commit()
    return export_job(job_id)


def run(job_id):
    return asyncio.run(enrich(job_id))
