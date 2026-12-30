"""Explicit zero-credit directory discovery jobs, then ordinary qualification.

Results are candidates, never qualified directly. All database updates use the
existing lead/job models; no schema migration or deletion is needed.
"""
import asyncio
import datetime
import json
from database import Lead,ScrapeJob,Setting,SessionLocal
from research.qualification import exclusion_keys,host,company_key
from research.directory_research import discover_directory_candidates
from research.niche_profiles import get_profile
from research.research_cache import cached_search
from scrapers.providers import public_search
from research.pipeline import enrich_lead

async def _search(q,n):
    return await cached_search(public_search,q,n)

async def _wait_ready(job_id):
    while True:
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            status=job.status if job else 'cancelled'
        if status!='paused':return status not in ('cancelled','failed','completed')
        await asyncio.sleep(1)

async def run_async(job_id, *, searcher=None, fetcher=None):
    if not await _wait_ready(job_id):return
    with SessionLocal() as db:
        job=db.get(ScrapeJob,job_id)
        if not job or job.status=='cancelled':return
        payload=json.loads(job.task_payload or '{}')
        if job.status in ('paused','cancelled'):return
        category,city,country,limit,mode=job.category,job.city,job.country,payload['limit'],payload['mode']
        job.status='running';job.started_at=job.started_at or datetime.datetime.utcnow();db.commit()
    try:
        # Persisted discovery checkpoint: resume only the existing candidates
        # instead of searching again after a restart.
        if payload.get('directory_discovery_complete'):
            discovered={'records':[],'pages_checked':payload.get('directory_pages_checked',0),'errors':payload.get('directory_errors',[])}
        else:
            discovered=await discover_directory_candidates(category,city,searcher or _search,fetcher,limit=min(limit*2,40))
        if not await _wait_ready(job_id):return
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if not job or job.status in ('cancelled','paused'):return
            rows=db.query(Lead.business_name,Lead.website,Lead.phone,Lead.id,Lead.scrape_job_id).all()
            names={company_key(x.business_name) for x in rows}
            domains={host(x.website) for x in rows if host(x.website)}
            exc=db.query(Setting).filter_by(key='tracker_exclusion_keys_v2').first()
            tracker=set(json.loads(exc.value or '[]')) if exc else set()
            duplicate=0
            for rec in discovered['records']:
                if company_key(rec['name']) in names or host(rec['website']) in domains or exclusion_keys(rec['name'],rec['website'],'',country)&tracker:
                    duplicate+=1;continue
                # Do not import contact values from directory until regular
                # enrichment has checked the company's official identity.
                lead=Lead(business_name=rec['name'],website=rec['website'],category=category,city=city,country=country,
                          source='contact_first',scrape_job_id=job_id,research_status='pending',qualification_status='needs_review',
                          status='researching',source_urls=rec['source'],
                          research_checks=json.dumps({'directory_seed':rec['source'],'directory_seed_record':rec}))
                db.add(lead);names.add(company_key(rec['name']));domains.add(host(rec['website']))
            db.flush()
            ids=[x.id for x in db.query(Lead.id).filter_by(scrape_job_id=job_id).all()]
            job.leads_scraped=len(ids);job.progress=10
            if not payload.get('directory_discovery_complete'):
                payload.update({'directory_discovery_complete':True,'directory_pages_checked':discovered['pages_checked'],'directory_candidates':len(discovered['records']),
                                'duplicate_skipped':duplicate,'directory_errors':discovered['errors'],'paid':False})
            job.task_payload=json.dumps(payload);db.commit()
        sem=asyncio.Semaphore(3)
        async def process(lead_id):
            async with sem:
                if not await _wait_ready(job_id):return
                with SessionLocal() as db:
                    job=db.get(ScrapeJob,job_id);lead=db.get(Lead,lead_id)
                    if not job or job.status in ('paused','cancelled') or not lead:return
                    if lead.research_status=='completed' and '"version": 5' in (lead.research_checks or ''):return
                    await enrich_lead(lead,db,qualified_mode=mode=='qualified')
                with SessionLocal() as db:
                    job=db.get(ScrapeJob,job_id)
                    if job and job.status=='running':
                        checked=db.query(Lead).filter(Lead.scrape_job_id==job_id,Lead.research_status.in_(['completed','blocked'])).count()
                        qual=db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed',qualification_status='qualified').count()
                        job.leads_found=qual if mode=='qualified' else db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed').count()
                        job.progress=min(99,10+90*checked/max(len(ids),1));db.commit()
        await asyncio.gather(*(process(i) for i in ids),return_exceptions=False)
        if not await _wait_ready(job_id):return
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if not job or job.status in ('cancelled','paused'):return
            qual=db.query(Lead).filter_by(scrape_job_id=job_id,research_status='completed',qualification_status='qualified').count()
            payload=json.loads(job.task_payload or '{}');payload['qualified_count']=qual
            job.task_payload=json.dumps(payload)
            job.status='completed';job.progress=100;job.completed_at=datetime.datetime.utcnow()
            if mode=='qualified':job.leads_found=qual
            if qual<limit and mode=='qualified':job.error_message=f'Qualified {qual}/{limit}. Public directory candidates exhausted or lacked evidence; no guessed contacts.'
            elif not ids:job.error_message='No verified public directory candidate found. Try another approved directory or standard local discovery.'
            db.commit()
    except Exception as exc:
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if job and job.status not in ('cancelled','paused'):
                job.status='failed';job.error_message='Contact-first research stopped: '+type(exc).__name__;job.completed_at=datetime.datetime.utcnow();db.commit()

def run(job_id):
    asyncio.run(run_async(job_id))
