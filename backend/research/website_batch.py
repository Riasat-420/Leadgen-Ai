"""Free, bounded, first-party batches. An approved CSV supplies company URLs only."""
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
import re
import time
from urllib.parse import urlsplit

from database import Lead, ScrapeJob, SessionLocal
from research.uk_sources import evidence
from research.caller_policy import VERSION, decide, identity_keys
from research.contact_v6 import contact_assess
from research.contact_v6_job import tracker
from research.evidence_ledger import save_live
from research.niche_role_adapter import role_candidates
from research.qualification import (assess, company_match, contact_evidence, geo_match, host,
                                    niche_match, exclusion_keys)
from research.safeguards import fresh, permitted_url
from scrapers.site_crawler import crawl_website, apply_crawl

PROVIDER = 'approved_websites'
WORKERS = 3


def seed(name, url):
    name, url = name.strip(), url.strip()
    parsed = urlsplit(url)
    if not (name and len(name)<=200 and len(url)<=500 and permitted_url(url)
            and parsed.scheme=='https' and '.' in host(url) and parsed.port in (None,443)
            and not parsed.query and not parsed.fragment and not re.search(r'[\s\\]',url)):
        raise ValueError('Use a company name and a permitted public HTTPS website without a query string.')
    return {'name':name, 'website':url}


def saved_keys(db, omit_job=None, delivery_except=None):
    keys = tracker(db,delivery_except=delivery_except)
    q = db.query(Lead.business_name,Lead.website,Lead.phone,Lead.email,Lead.decision_maker_name,
                 Lead.decision_maker_email,Lead.decision_maker_phone)
    if omit_job is not None:
        q = q.filter((Lead.scrape_job_id.is_(None)) | (Lead.scrape_job_id!=omit_job))
    for row in q.yield_per(500):
        keys.update(identity_keys(row))
    return keys


def analyse(row, category, job_id, result):
    lead = Lead(business_name=row['name'], website=row['website'], category=category, country='UK',
                city='UK', source=PROVIDER, scrape_job_id=job_id, status='new', hiring_status='Unknown',
                qualification_status='needs_review', research_status='completed',
                research_completed_at=datetime.now(timezone.utc).replace(tzinfo=None))
    pages = [p for p in result.get('pages',[]) if host(p.get('url'))==host(lead.website)
             and permitted_url(p.get('url')) and p['url'].startswith('https://')]
    result['pages'] = pages
    # Product reviews and author bios are never leadership evidence.
    result['people'] = [p for page in pages if not re.match(r'/products?/',urlsplit(page['url']).path)
                        for p in page.get('people',[])]
    result['people'].extend(role_candidates(lead,[p for p in pages if not re.match(r'/products?/',urlsplit(p['url']).path)]))
    apply_crawl(lead,result)
    text = ' '.join(str(p.get(k) or '') for p in pages for k in ('title','description','text'))
    niche = niche_match(category,text)
    if category=='Ecommerce':
        niche = (any(p.get('retail_controls') for p in pages) or bool(re.search(
            r'\b(?:add to (?:cart|basket|bag)|buy now|secure checkout)\b',text,re.I)))
        if re.search(r'\b(?:wholesale only|trade only|do not sell to the public)\b',text,re.I):
            niche = False
    # A shipping destination, ccTLD or a UK keyword alone is insufficient.
    address = re.search(r'\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b',text,re.I)
    geo = bool(address and not re.match(r'(?:JE|GY|IM)\d',address[0],re.I)
               and geo_match('UK','UK','',text))
    urls = [p['url'] for p in pages]
    paths = [urlsplit(u).path for u in urls]
    attempted = (any(re.search(r'contact|office|branch|get-in-touch',p,re.I) for p in paths)
                 and any(re.search(r'team|about|people|director|story|leadership|founder',p,re.I) for p in paths)
                 and not result.get('errors'))
    stamp = datetime.now(timezone.utc).isoformat()
    fit_proof = {}
    for page in pages:
        content = ' '.join(str(page.get(k) or '') for k in ('title','description','text'))
        for field,match in (
            ('identity',re.search(re.escape(lead.business_name),content,re.I)),
            ('geography',re.search(re.escape(address[0]),content,re.I) if address else None),
            ('niche',evidence(category,content))):
            if match and field not in fit_proof:
                fit_proof[field]=dict(value=match[0],source_url=page['url'],checked_at=stamp,
                                      excerpt=content[max(0,match.start()-60):match.end()+60])
        if category=='Ecommerce' and page.get('retail_controls') and page.get('retail_excerpt'):
            fit_proof.setdefault('niche',dict(value=category,source_url=page['url'],checked_at=stamp,
                                              excerpt=page['retail_excerpt']))
    checks = dict(fit_evidence=fit_proof,fit=dict(identity=company_match(lead.business_name,text), niche=niche, geography=geo,
                           requested_category=category, postcode=address[0] if address else ''),
                  website=dict(status=result.get('status'),pages=len(pages),urls=urls),
                  direct_search=dict(completed=attempted, checked_at=stamp,pages=urls),
                  contact_evidence=contact_evidence(lead,result),new_export_eligible=True,
                  policy_version=VERSION)
    decision = decide(lead,checks)
    checks['qualification'] = assess(lead,checks)
    checks['contact_quality_v6'] = contact_assess(lead,checks)
    if decision.tier=='agency_phone':
        proof = checks['contact_evidence']
        checks['agency_quality'] = dict(version=1,status='verified',subtype='agency_qualified',
            direct_contact_status='attempted_unavailable',country='UK',audited_at=stamp,
            decision_maker_name=lead.decision_maker_name,decision_maker_title=lead.decision_maker_title,
            business_source=urls[0],identity_source=proof['decision_maker_name']['source_url'],
            route_source=proof['business_phone']['source_url'],route_type='business_phone',route_value=lead.phone)
    if decision.eligible:
        lead.qualification_status = ('qualified' if checks['qualification']['status']=='qualified'
                                     else checks['contact_quality_v6']['status'])
    lead.qualification_reason = decision.reason or decision.tier
    checks['caller_tier'] = decision.tier
    checks['review_reason'] = decision.reason
    checks['new_export_eligible'] = decision.eligible
    lead.research_checks = json.dumps(checks,ensure_ascii=False)
    # Retain only the bounded field claims and retrieval metadata for this batch.
    lead.website_data = None
    return lead, checks, decision


async def fetch(row, category, job_id):
    start = time.monotonic()
    try:
        for attempt in range(2):
            result = await crawl_website(row['website'],max_pages=6,budget=40,paced=True,verify_store=category=='Ecommerce')
            errors = {str(e.get('error')) for e in result.get('errors',[])}
            if errors & {'HTTP_401','HTTP_403','HTTP_429','challenge','robots_or_access'}:
                return None,'blocked',time.monotonic()-start
            if result.get('pages'):
                return analyse(row,category,job_id,result),result.get('status','completed'),time.monotonic()-start
            if attempt or not errors.intersection({'ReadTimeout','ConnectTimeout','502','503','504','Crawl time budget reached'}):
                return None,'unavailable',time.monotonic()-start
            await asyncio.sleep(2)
    except Exception as exc:
        return None,'error_'+type(exc).__name__,time.monotonic()-start


async def run_async(job_id):
    """One coordinator, short transactions, cursor committed atomically with each microbatch."""
    start = time.monotonic()
    try:
        with SessionLocal() as db:
            job = db.get(ScrapeJob,job_id)
            if not job or job.status not in ('pending','running','paused'):
                return
            if job.status=='pending':
                job.status='running'
            job.started_at = job.started_at or datetime.now(timezone.utc).replace(tzinfo=None)
            category = job.category
            db.commit()
            known = saved_keys(db)
        while True:
            with SessionLocal() as db:
                job = db.get(ScrapeJob,job_id)
                if not job or job.status not in ('running','paused'):
                    return
                paused = job.status=='paused'
                data = json.loads(job.task_payload)
                found = job.leads_found or 0
            if paused:
                await asyncio.sleep(1)
                continue
            cursor,limit = data['cursor'],data['limit']
            metrics = Counter(data.get('actor_metrics',{}))
            if not fresh(data.get('approved_at'),1):
                raise ValueError('Source permission window expired')
            batch = []
            taken = set()
            while cursor<len(data['seeds']) and len(batch)<min(WORKERS,limit-found):
                row = data['seeds'][cursor]
                cursor += 1
                keys = exclusion_keys(row['name'],row['website'],'')
                if not permitted_url(row['website']):
                    metrics['denied'] += 1
                elif keys & known or keys & taken:
                    metrics['duplicate'] += 1
                else:
                    batch.append(row)
                    taken.update(keys)
            results = await asyncio.gather(*(fetch(row,category,job_id) for row in batch))
            with SessionLocal() as db:
                job = db.get(ScrapeJob,job_id)
                if not job or job.status not in ('running','paused'):
                    return
                if job.status=='paused':
                    continue
                if json.loads(job.task_payload)['cursor'] != data['cursor']:
                    return
                known.update(tracker(db))
                for candidate,state,seconds in results:
                    metrics['checked'] += 1
                    metrics[state] += 1
                    metrics['fetch_ms'] += round(seconds*1000)
                    if state.startswith('error_') or state in ('blocked','unavailable'):
                        metrics['fetch_failures'] += 1
                    if not candidate:
                        continue
                    lead,checks,decision = candidate
                    for k in ('identity','niche','geography'):
                        metrics['fit_'+k] += int(checks['fit'][k])
                    metrics['pages'] += checks['website']['pages']
                    for field in checks['contact_evidence']:
                        metrics['proof_'+field]+=1
                    keys = identity_keys(lead)
                    if keys & known:
                        metrics['duplicate'] += 1
                        continue
                    known.update(keys)
                    db.add(lead)
                    db.flush()
                    save_live(db,lead,checks)
                    metrics[decision.reason or decision.tier] += 1
                    found += int(decision.eligible)
                stop = ('target_met' if found>=limit else 'retrieval_failed' if metrics['checked']>=10 and metrics['fetch_failures']==metrics['checked']
                        else 'zero_yield' if not found and metrics['checked']>=100
                        else 'input_exhausted' if cursor>=len(data['seeds']) else '')
                data.update(cursor=cursor,actor_metrics=dict(metrics),eligible_candidates=found,
                            duplicate_skipped=metrics['duplicate'],qualified_count=metrics['full'],
                            contact_qualified_count=metrics['contact']+metrics['full'],
                            agency_qualified_count=metrics['agency_phone'],direct_phone_count=metrics['direct_phone'],
                            elapsed_seconds=round(time.monotonic()-start,2),stop_reason=stop)
                job.leads_scraped = metrics['checked']
                job.leads_found = found
                job.progress = 100 if stop else round(100*cursor/len(data['seeds']),1)
                if stop:
                    job.status='completed'
                    job.completed_at=datetime.now(timezone.utc).replace(tzinfo=None)
                    job.error_message=None if found>=limit else f'{found}/{limit} ready for screening. {stop.replace("_"," ")}.'
                    data['input_count']=len(data.pop('seeds'))
                job.task_payload=json.dumps(data)
                db.commit()
                if stop:
                    return
    except Exception as exc:
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if job and job.status in ('running','pending','paused'):
                job.status='failed'
                job.error_message=f'Website batch stopped ({type(exc).__name__}). Saved rows retained.'
                db.commit()
        raise


def run(job_id):
    asyncio.run(run_async(job_id))
