"""Free NHS organisation directory batches with bounded concurrent detail lookups."""
import asyncio
import csv
import datetime
import json
import time
from pathlib import Path
import httpx
from database import Lead, ScrapeJob, SessionLocal

BASE = 'https://directory.spineservices.nhs.uk/ORD/2-0-0/organisations'
EXPORTS = Path(__file__).resolve().parents[2] / 'data' / 'exports'
ROLES = {'dental': 'RO110', 'gp': 'RO177'}


def role_for(category):
    text = category.lower()
    if any(word in text for word in ('dent', 'orthodont')):
        return 'RO110'
    if any(word in text for word in ('gp', 'doctor', 'general pract', 'surgery')):
        return 'RO177'
    raise ValueError('NHS directory supports dental practices or GP practices.')


async def active(job_id):
    while True:
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            if not job or job.status in ('cancelled', 'cancel_requested'):
                return False
            paused = job.status == 'paused'
        if not paused:
            return True
        await asyncio.sleep(1)


def export_job(job_id):
    EXPORTS.mkdir(parents=True, exist_ok=True)
    path = EXPORTS / f'UK_Healthcare_NHS_batch_{job_id}.csv'
    with SessionLocal() as db, path.open('w', encoding='utf-8-sig', newline='') as out:
        fields = ['Company Name', 'Company Website', 'Business Email', 'Business Phone',
                  'Decision-maker Name', 'Decision-maker Job Title', 'Decision-maker Email',
                  'Decision-maker Phone', 'LinkedIn Profile', 'Note', 'Remarks',
                  'Hiring Status (Hiring / Not Hiring / Unknown)', 'City', 'Address',
                  'Qualification', 'Source']
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for lead in db.query(Lead).filter_by(scrape_job_id=job_id).order_by(Lead.id):
            writer.writerow(dict(zip(fields, [
                lead.business_name, lead.website, lead.email, lead.phone,
                lead.decision_maker_name, lead.decision_maker_title, lead.decision_maker_email,
                lead.decision_maker_phone, lead.linkedin_profile, lead.notes, '',
                lead.hiring_status, lead.city, lead.address, lead.qualification_status, lead.source_urls])))
    return str(path)


async def collect(job_id):
    began = time.monotonic()
    failures = []
    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        options = json.loads(job.task_payload)
        role = role_for(job.category)
        limit = options['limit']
        city = job.city.strip()
        if job.status != 'paused':
            job.status = 'running'
        job.started_at = job.started_at or datetime.datetime.utcnow()
        db.commit()
    semaphore = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        async def get(url, params=None):
            for attempt in range(3):
                response = await client.get(url, params=params)
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    delay = response.headers.get('Retry-After', '2')
                    await asyncio.sleep(min(60, float(delay)) if delay.isdigit() else 2)
                    continue
                response.raise_for_status()
                return response.json()

        async def detail(row):
            async with semaphore:
                if not await active(job_id):
                    return
                code = row['OrgId']
                source = BASE + '/' + code
                try:
                    org = (await get(source))['Organisation']
                    if org.get('Status') != 'Active':
                        return
                    geo = org.get('GeoLoc', {}).get('Location', {})
                    if geo.get('Country', '').upper() not in ('ENGLAND', 'SCOTLAND', 'WALES', 'NORTHERN IRELAND', 'UNITED KINGDOM'):
                        return
                    if not any(r.get('id') == role and r.get('Status') == 'Active'
                               for r in org.get('Roles', {}).get('Role', [])):
                        return
                    contacts = org.get('Contacts', {}).get('Contact', [])
                    phone = next((c['value'] for c in contacts if c.get('type') == 'tel'), '')
                    email = next((c['value'] for c in contacts if c.get('type') == 'email'), '')
                    website = next((c['value'] for c in contacts if c.get('type') in ('http', 'url', 'web')
                                    and c.get('value', '').startswith(('https://', 'http://'))), '')
                    address = ', '.join(geo[k] for k in ('AddrLn1', 'AddrLn2', 'AddrLn3', 'Town', 'PostCode') if geo.get(k))
                    with SessionLocal() as db:
                        job = db.get(ScrapeJob, job_id)
                        if job.status in ('cancelled', 'cancel_requested'):
                            return
                        # ODS identity is location-level. Do not merge branches by shared phone/domain.
                        if db.query(Lead.id).filter(Lead.source == 'nhs_ods', Lead.research_sources == json.dumps([source])).first():
                            return
                        same = db.query(Lead.id).filter(Lead.business_name == org['Name'], Lead.address == address).first()
                        if same:
                            return
                        lead = Lead(business_name=org['Name'], category='Dental practice' if role == 'RO110' else 'GP practice',
                                    phone=phone or None, email=email or None, website=website or None,
                                    has_website=bool(website), address=address, city=geo.get('Town'),
                                    country='United Kingdom', source='nhs_ods', source_urls=source,
                                    research_sources=json.dumps([source]), scrape_job_id=job_id,
                                    research_status='completed', qualification_status='needs_review',
                                    qualification_reason='Active NHS directory record. Decision-maker and current contact details need website verification.',
                                    hiring_status='Unknown',
                                    notes=f"{'Dental' if role == 'RO110' else 'GP'} practice in {geo.get('Town', '')}.",
                                    research_checks=json.dumps({'directory': {'status':'active', 'ods_code':code,
                                        'source':source, 'last_changed':org.get('LastChangeDate')},
                                        'decision_maker':{'status':'not_checked'}, 'hiring_signals':{'status':'not_checked'},
                                        'pipeline':{'status':'directory_pass_complete'}}),
                                    research_completed_at=datetime.datetime.utcnow())
                        db.add(lead)
                        db.flush()
                        count = db.query(Lead).filter_by(scrape_job_id=job_id).count()
                        job.leads_scraped = count
                        job.progress = min(99, 100 * count / limit)
                        db.commit()
                except Exception as exc:
                    failures.append({'code': code, 'error': type(exc).__name__})

        offset = 0
        # Walk enough pages to replace duplicates, without silently exhausting a national register.
        while offset < 5000 and await active(job_id):
            with SessionLocal() as db:
                count = db.query(Lead).filter_by(scrape_job_id=job_id).count()
            if count >= limit:
                break
            params = {'PrimaryRoleId': role, 'Status': 'Active', 'Limit': min(200, limit-count)}
            if offset:
                params['Offset'] = offset + 1
            if city.lower() not in ('uk', 'united kingdom', 'all', 'national'):
                params['Town'] = city
            rows = (await get(BASE, params)).get('Organisations', [])
            if not rows:
                break
            await asyncio.gather(*(detail(row) for row in rows))
            offset += len(rows)
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            if job.status not in ('cancelled', 'cancel_requested'):
                count = db.query(Lead).filter_by(scrape_job_id=job_id).count()
                job.status, job.progress = 'completed', 100
                job.leads_scraped = count
                job.leads_found = 0  # No directory row is a qualified decision-maker lead.
                job.completed_at = datetime.datetime.utcnow()
                payload = json.loads(job.task_payload)
                payload.update(elapsed_seconds=round(time.monotonic()-began, 1), failures=failures,
                               directory_records=count, enrichment='pending')
                job.task_payload = json.dumps(payload)
                job.error_message = f'{count}/{limit} new directory records. {len(failures)} detail failures.' if count < limit or failures else None
                db.commit()
    return export_job(job_id)


def run(job_id):
    try:
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            payload = json.loads(job.task_payload)
        if payload.get('enrichment') != 'running':
            asyncio.run(collect(job_id))
        from scrapers.nhs_enrichment import run as enrich
        return enrich(job_id)
    except Exception as exc:
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            if job and job.status != 'cancelled':
                job.status = 'failed'
                job.error_message = str(exc)
                job.completed_at = datetime.datetime.utcnow()
                db.commit()
        raise
