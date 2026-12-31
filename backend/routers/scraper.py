"""
Scraper Router — Launch and monitor scraping jobs across all platforms.
Supports Google Maps, Upwork, Freelancer, LinkedIn, and Fiverr.
"""
import asyncio
import threading
import csv
import io
import datetime
import json
import sys
from typing import Optional, Literal
from scrapers import apify_maps

from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db, ScrapeJob, Lead, SessionLocal
from scrapers.google_maps import scrape_google_maps
from scrapers.upwork_scraper import scrape_upwork
from scrapers.freelancer_scraper import scrape_freelancer
from scrapers.linkedin_scraper import scrape_linkedin
from scrapers.fiverr_scraper import scrape_fiverr
from config import DEFAULT_TARGETS, DEFAULT_MAX_RESULTS
from research.pipeline import process_job_leads, _pitch_notes
from research.qualification import assess, phone, company_key, host
from verification_xlsx import workbook

router = APIRouter(prefix="/api/scrape", tags=["scraper"])


class ScrapeRequest(BaseModel):
    provider: Literal["local", "apify", "auto", "nhs_ods", "contact_first", "hybrid"] = "auto"
    mode: Literal["qualified", "contact_qualified", "research"] = "qualified"
    category: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=200)
    country: str = Field(default='Unknown', max_length=120)
    keywords: str = Field(default='', max_length=400)
    max_results: int = Field(default=150, ge=1, le=200)
    allow_paid: bool = False
    max_charge_usd: Optional[float] = Field(default=None,ge=0.01,le=25)
    batch_size: Optional[int] = Field(default=None, ge=1, le=200)


class PlatformScrapeRequest(BaseModel):
    platform: str       # upwork | freelancer | linkedin | fiverr
    keyword: str
    city: Optional[str] = "Remote"
    country: Optional[str] = "Global"
    max_results: Optional[int] = 30
    budget_range: Optional[str] = "any"


def _job_to_dict(job: ScrapeJob) -> dict:
    payload = json.loads(job.task_payload or '{}')
    return {
        "id": job.id,
        "query": job.query,
        "city": job.city,
        "category": job.category,
        "country": job.country,
        "limit":payload.get("limit"),"provider":payload.get("provider"),"direct_phone_count":payload.get("direct_phone_count",0),
        "stop_reason":payload.get("stop_reason"),"released":payload.get("delivery",{}).get("count",0),
        "mode": payload.get('mode', 'research'),
        "status": job.status,
        "leads_found": job.leads_found,
        "leads_scraped": job.leads_scraped,
        "qualified_count": payload.get('qualified_count'),
        "contact_qualified_count": payload.get("contact_qualified_count"),
        "agency_qualified_count": payload.get("agency_qualified_count", (payload.get("manual_audit") or {}).get("agency_qualified_count", (payload.get("v73_registry_postcode_pilot") or {}).get("agency_qualified",0))),
        "actor_metrics":payload.get('actor_metrics'),"scout_suggestions":payload.get('scout_suggestions'),
        "coverage": payload.get("coverage"), "source_metrics":payload.get("source_metrics"), "elapsed_seconds":payload.get("elapsed_seconds"),
        "eligible_candidates": payload.get('eligible_candidates'),
        "profiles_seen":payload.get('profiles_seen'),"profiles_examined":payload.get('profiles_examined'),
        "foreign_skipped": payload.get('foreign_skipped'),
        "duplicate_skipped": payload.get('duplicate_skipped'),
        "search_scopes": payload.get('search_scopes'),
        "progress": job.progress,
        "error_message": job.error_message,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "controls": {
            "can_pause": job.status == "running" and not job.query.startswith("[Apify "),
            "can_resume": job.status == "paused",
            "can_cancel": job.status in {"pending", "running", "paused"},
            "can_delete": not payload.get("delivery") and job.status not in {"running", "paused", "pending"},
        },
    }


# ── Google Maps (async via new event loop) ─────────────────

def _run_google_maps_sync(job_id: int, query: str, city: str, category: str,
                          country: str, max_results: int, mode: str = "qualified"):
    # Uvicorn's Windows selector loop cannot spawn the Playwright driver.
    loop = asyncio.ProactorEventLoop() if sys.platform == 'win32' else asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(
            scrape_google_maps(query, city, category, country, job_id, max_results, mode)
        )
    finally:
        loop.close()


@router.post("/start")
def start_scrape(req: ScrapeRequest, background_tasks: BackgroundTasks,
                 db: Session = Depends(get_db)):
    if not req.category.strip() or not req.city.strip():
        raise HTTPException(400, 'Provide a category and city.')
    query = f"{req.category} {req.keywords} in {req.city}" if req.keywords else f"{req.category} in {req.city}"

    limit = req.batch_size or req.max_results or DEFAULT_MAX_RESULTS
    if any(json.loads(row.task_payload or '{}').get('provider')=='approved_websites'
           for row in db.query(ScrapeJob.task_payload).filter(ScrapeJob.status.in_(['pending','running','paused']))):
        raise HTTPException(409,'Finish the active website batch first')
    if req.provider=='hybrid':
        from research.hybrid_v72 import run as run_hybrid,supported
        country=req.country if req.country not in ('','Unknown') else 'UK'
        if not supported(req.category,req.city,country,query):
            raise HTTPException(400,'Hybrid pilot: nationwide UK Real Estate or Ecommerce fashion/clothing keywords only.')
        from research.niche_profiles import get_profile
        if get_profile(req.category)['name']=='Ecommerce':
            raise HTTPException(400,'The former fashion index is restricted. Choose the approved website batch instead.')
        if limit>100:raise HTTPException(400,'Hybrid pilot is capped at 100 leads per run.')
        if req.mode=='research':raise HTTPException(400,'Hybrid pilot supports full or contact qualification, not research-only.')
        if db.query(ScrapeJob).filter(ScrapeJob.status.in_(['pending','running','paused'])).first():
            raise HTTPException(409,'Finish the active batch before starting the hybrid pilot.')
        job=ScrapeJob(query=f'[Hybrid V7.2] {query}',city=req.city,category=req.category,country=country,status='pending',task_payload=json.dumps({'provider':'hybrid','limit':limit,'mode':req.mode,'paid':False,'workers':3}))
        db.add(job);db.commit();db.refresh(job);background_tasks.add_task(run_hybrid,job.id)
        return {'job_id':job.id,'mode':req.mode,'message':'Hybrid pilot: agency, contact and source scout actors; one bounded qualification queue.'}
    if req.mode == 'contact_qualified' and req.provider not in ('contact_first','auto'):
        raise HTTPException(400,'Contact-qualified mode uses approved contact-first directory adapters.')
    if req.provider in ('contact_first','auto'):
        from research.contact_v6 import sources_for
        if sources_for(req.category):
            from research.contact_v6_job import run as run_v6
            country=req.country if req.country not in ('','Unknown') else 'UK'
            job=ScrapeJob(query=f'[V6 Contact-first] {query}',city=req.city,category=req.category,country=country,status='pending',task_payload=json.dumps({'provider':'contact_first_v6','limit':limit,'mode':req.mode,'paid':False}))
            db.add(job);db.commit();db.refresh(job);background_tasks.add_task(run_v6,job.id)
            return {'job_id':job.id,'mode':req.mode,'message':'V6 official contact-first research started; separate full and contact tiers, no paid credits.'}
        if req.mode=='contact_qualified':raise HTTPException(400,'No tested v6 independent-contact adapter for this niche yet. Use complete qualification.')
    if req.provider == 'contact_first':
        from research.niche_profiles import get_profile
        from research.contact_first import run
        policy=get_profile(req.category)
        if policy.get('enabled',True) is False:
            raise HTTPException(400,'This niche/region profile is disabled')
        if not any(x.get('enabled') and x.get('detail_path') for x in policy.get('sources',[])):
            raise HTTPException(400,'No enabled contact-first directory adapter for this niche. Use Local discovery and verification, or configure a public source.')
        country=req.country if req.country not in ('','Unknown') else policy.get('country','UK')
        job=ScrapeJob(query=f'[Contact-first] {query}',city=req.city,category=req.category,country=country,status='pending',
                      task_payload=json.dumps({'provider':'contact_first','limit':limit,'mode':req.mode,'paid':False}))
        db.add(job);db.commit();db.refresh(job)
        background_tasks.add_task(run,job.id)
        return {'job_id':job.id,'mode':req.mode,'message':'Free contact-first public directory discovery started. All candidates require the same strict gate.'}
    if req.provider == 'nhs_ods':
        from scrapers.nhs_directory import role_for, run
        if req.country.strip().lower() not in ('uk', 'united kingdom', 'gb'):
            raise HTTPException(400, 'NHS directory requires UK or United Kingdom.')
        try:
            role_for(req.category)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        job = ScrapeJob(query=f'[NHS directory] {query}', city=req.city,
                       category=req.category, country='United Kingdom', status='pending',
                       task_payload=json.dumps({'provider':'nhs_ods','limit':limit,'mode':'research'}))
        db.add(job)
        db.commit()
        background_tasks.add_task(run, job.id)
        return {'job_id':job.id, 'mode':'research', 'message':'NHS directory batch started. Decision-maker enrichment follows separately.'}
    # Auto is local-first: Google Maps discovery runs through Playwright and
    # website enrichment uses the configured Firecrawl/local provider chain.
    # Apify is only launched when the user explicitly selects it.
    if req.provider == "apify":
        if not req.allow_paid:
            raise HTTPException(400, "Apify may incur charges. Explicit paid-run approval is required.")
        if req.max_charge_usd is None:
            raise HTTPException(400,"Enter and approve a maximum USD cost before starting Apify.")
        if not 1 <= limit <= 100 or not req.city.strip() or not req.category.strip():
            raise HTTPException(400, "Provide a category, city and 1–100 results.")
        try:
            token, run_id = apify_maps.launch(query, req.country, limit, req.max_charge_usd)
        except HTTPException:
            raise
        job = ScrapeJob(query=f"[Apify {run_id}] {query}", city=req.city,
                        category=req.category, country=req.country, status="running",
                        task_payload=json.dumps({'provider':'apify','run_id':run_id,'limit':limit,'mode':req.mode,'budget_usd':req.max_charge_usd,'paid':True}),
                        started_at=datetime.datetime.utcnow())
        try:
            db.add(job)
            db.commit()
        except Exception:
            db.rollback()
            apify_maps.request(token, f"actor-runs/{run_id}/abort", "POST")
            raise
        background_tasks.add_task(apify_maps.collect, job.id, token, run_id, limit, req.mode)
        return {"job_id": job.id, "run_id": run_id, "mode": req.mode, "message": "Apify scrape started"}

    job = ScrapeJob(
        query=query,
        city=req.city,
        category=req.category,
        country=req.country,
        status="pending",
        task_payload=json.dumps({'provider':'local','limit':limit,'mode':req.mode}),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    background_tasks.add_task(
        _run_google_maps_sync,
        job.id, query, req.city, req.category, req.country,
        limit, req.mode,
    )

    return {"job_id": job.id, "mode": req.mode,
            "message": f"Google Maps {req.mode} batch started for '{query}'"}


def recover_jobs():
    """Recover persisted work on a single-server restart, without starting billed runs."""
    with SessionLocal() as db:
        jobs = db.query(ScrapeJob).filter(ScrapeJob.status.in_(['pending','running','paused'])).all()
        for job in jobs:
            try:
                payload=json.loads(job.task_payload or '{}')
                if payload.get('provider')=='approved_websites':
                    from research.website_batch import run
                    threading.Thread(target=run,args=(job.id,),daemon=True).start()
                elif payload.get('provider')=='nhs_ods':
                    from scrapers.nhs_directory import run
                    threading.Thread(target=run,args=(job.id,),daemon=True).start()
                elif payload.get('provider')=='hybrid':
                    from research.hybrid_v72 import run
                    threading.Thread(target=run,args=(job.id,),daemon=True).start()
                elif payload.get('provider')=='contact_first_v6':
                    from research.contact_v6_job import run
                    threading.Thread(target=run,args=(job.id,),daemon=True).start()
                elif payload.get('provider')=='contact_first':
                    from research.contact_first import run
                    threading.Thread(target=run,args=(job.id,),daemon=True).start()
                elif payload.get('provider')=='local':
                    args=(job.id,job.query,job.city,job.category,job.country,payload['limit'],payload.get('mode','qualified'))
                    threading.Thread(target=_run_google_maps_sync,args=args,daemon=True).start()
                elif payload.get('provider')=='apify':
                    token,_=apify_maps.credentials()
                    threading.Thread(target=apify_maps.collect,args=(job.id,token,payload['run_id'],payload['limit'],payload.get('mode','qualified')),daemon=True).start()
                else:
                    job.status='failed'
                    job.error_message='Server restarted; this older job has no saved task parameters. Start a new search.'
                    job.completed_at=datetime.datetime.utcnow()
            except Exception:
                job.status='failed'
                job.error_message='Could not recover job. Check provider configuration and restart the search.'
        db.commit()


# ── Platform scrapers (Upwork, Freelancer, LinkedIn, Fiverr) ─

def _run_platform_scraper(platform: str, keyword: str, job_id: int, max_results: int, city: str = "Remote", country: str = "Global", budget_range: str = "any"):
    """Run the appropriate platform scraper in a background thread."""
    scraper_map = {
        "upwork":     scrape_upwork,
        "freelancer": scrape_freelancer,
        "linkedin":   scrape_linkedin,
        "fiverr":     scrape_fiverr,
    }
    fn = scraper_map.get(platform)
    if fn:
        fn(keyword, job_id, max_results, city, country, budget_range)
        # Platform adapters save raw records first. Gate them behind the same
        # public-research pass used by Maps and Apify.
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            if job and job.status == 'completed':
                job.status = 'researching'
                db.commit()
        process_job_leads(job_id)
        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            if job:
                job.status = 'completed'
                payload = json.loads(job.task_payload or '{}')
                leads_query = db.query(Lead).filter_by(scrape_job_id=job_id, research_status='completed')
                if payload.get('mode', 'research') == 'qualified':
                    leads_query = leads_query.filter(Lead.qualification_status == 'qualified')
                job.leads_found = leads_query.count()
                job.progress = 100
                job.completed_at = job.completed_at or datetime.datetime.utcnow()
                db.commit()
    else:
        print(f"[Scraper Router] Unknown platform: {platform}")


@router.post("/platform")
def start_platform_scrape(req: PlatformScrapeRequest, background_tasks: BackgroundTasks,
                           db: Session = Depends(get_db)):
    """Launch a scraping job for Upwork, Freelancer, LinkedIn, or Fiverr."""
    platform_labels = {
        "upwork": "Upwork",
        "freelancer": "Freelancer.com",
        "linkedin": "LinkedIn",
        "fiverr": "Fiverr",
    }
    label = platform_labels.get(req.platform, req.platform.title())
    query = f"[{label}] {req.keyword}"
    
    # Include location in query title if customized
    locs = []
    if req.city and req.city != "Remote":
        locs.append(req.city)
    if req.country and req.country != "Global":
        locs.append(req.country)
    if locs:
        query += f" ({', '.join(locs)})"

    job = ScrapeJob(
        query=query,
        city=req.city or "Remote",
        category=req.keyword,
        country=req.country or "Global",
        status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    background_tasks.add_task(
        _run_platform_scraper,
        req.platform, req.keyword, job.id, req.max_results, req.city, req.country, req.budget_range
    )

    return {
        "job_id": job.id,
        "message": f"{label} scrape started for '{req.keyword}'",
        "platform": req.platform,
    }


@router.get("/status/{job_id}")
def get_job_status(job_id: int, db: Session = Depends(get_db)):
    job = db.query(ScrapeJob).filter(ScrapeJob.id == job_id).first()
    if not job:
        return {"error": "Job not found"}
    return _job_to_dict(job)


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db), limit: int = 200):
    jobs = (
        db.query(ScrapeJob)
        .order_by(ScrapeJob.created_at.desc())
        .limit(limit)
        .all()
    )
    return [_job_to_dict(j) for j in jobs]


def _get_job_or_404(job_id: int, db: Session) -> ScrapeJob:
    job = db.query(ScrapeJob).filter(ScrapeJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Scrape job not found")
    return job


@router.post("/{job_id}/pause")
def pause_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job_or_404(job_id, db)
    if job.query.startswith("[Apify "):
        raise HTTPException(409, "Apify runs can be cancelled but cannot be paused.")
    if job.status != "running":
        raise HTTPException(status_code=409, detail="Only running jobs can be paused")
    job.status = "paused"
    db.commit()
    return _job_to_dict(job)


@router.post("/{job_id}/resume")
def resume_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job_or_404(job_id, db)
    if job.status != "paused":
        raise HTTPException(status_code=409, detail="Only paused jobs can be resumed")
    job.status = "running"
    db.commit()
    return _job_to_dict(job)


@router.post("/{job_id}/cancel")
def cancel_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job_or_404(job_id, db)
    if job.status in {"completed", "failed", "cancelled"}:
        raise HTTPException(status_code=409, detail="Job is already finished")
    job.status = "cancelled"
    job.completed_at = datetime.datetime.utcnow()
    db.commit()
    return _job_to_dict(job)


@router.delete("/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job_or_404(job_id, db)
    if job.status in {"running", "paused", "pending"}:
        raise HTTPException(status_code=409, detail="Cancel the job before deleting it")
    if json.loads(job.task_payload or '{}').get('delivery'):
        raise HTTPException(409,'Released batches retain their delivery manifest.')
    db.query(Lead).filter(Lead.scrape_job_id == job_id).delete(synchronize_session=False)
    db.delete(job)
    db.commit()
    return {"message": f"Job {job_id} and its assigned leads were deleted"}


@router.get("/{job_id}/export")
def export_job(job_id: int, db: Session = Depends(get_db), file_format: Literal['xlsx','csv']='csv', tier: Literal['job','full','contact']='job'):
    job = _get_job_or_404(job_id, db)
    leads = (db.query(Lead).filter(Lead.scrape_job_id == job_id)
             .order_by(Lead.created_at.asc(), Lead.id.asc()).all())
    payload=json.loads(job.task_payload or '{}')
    strict=tier=='full' or (tier=='job' and payload.get('mode')=='qualified')
    contact_only=tier=='contact' or (tier=='job' and payload.get('mode')=='contact_qualified')
    from research.caller_policy import held, decide, identity_keys
    caller=tier=='job' and payload.get('mode')=='caller'
    v6=payload.get('provider')=='contact_first_v6'
    headers = [
        "Company Name", "Company Website", "Business Email", "Business Phone",
        "Decision-maker Name", "Decision-maker Job Title", "Decision-maker Email",
        "Decision-maker Phone", "Caller Name", "Remarks", "LinkedIn Profile", "Note",
        "Hiring Status (Hiring / Not Hiring / Unknown)", "Column 14", "Column 15",
    ]
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=headers)
    writer.writeheader()
    rows=[headers]
    audit=[["Company Name","Field","Value","Public source"]]
    seen=set()
    from research.contact_v6_job import tracker
    exclusion_index=tracker(db) if strict or contact_only or caller else set()
    for lead in leads:
        existing_note = lead.notes
        try:
            checks = json.loads(lead.research_checks or '{}')
        except (TypeError, ValueError):
            checks = {}
        if not isinstance(checks,dict):continue
        if (caller or strict or contact_only) and held(lead,checks):continue
        if caller:
            decision=decide(lead,checks)
            keys=identity_keys(lead)
            if not decision.eligible or keys & (seen|exclusion_index):continue
            seen.update(keys)
            for field in decision.fields:
                item=checks['contact_evidence'][field]
                audit.append([lead.business_name,field,item.get('value'),item.get('source_url')])
        elif contact_only or (strict and v6):
            from research.contact_v6 import contact_assess,person_keys
            if lead.research_status!='completed' or lead.qualification_status not in ('qualified','contact_qualified') or contact_assess(lead,checks)['status']!='contact_qualified':continue
            if strict and (lead.qualification_status!='qualified' or assess(lead,checks)['status']!='qualified'):continue
            keys=person_keys(lead.decision_maker_name,lead.decision_maker_email,lead.decision_maker_phone)
            if keys & (seen|exclusion_index):continue
            seen.update(keys)
            if len(rows)-1>=int(payload.get('limit') or 200):break
            for field,item in checks.get('contact_evidence',{}).items():audit.append([lead.business_name,field,item.get('value'),item.get('source_url')])
        elif strict:
            if lead.research_status!='completed' or lead.qualification_status!='qualified' or assess(lead,checks)['status']!='qualified':
                continue
            from research.qualification import exclusion_keys
            excluded=exclusion_keys(lead.business_name,lead.website,lead.phone,lead.country or 'UK',business_email=lead.email,decision_email=lead.decision_maker_email,decision_phone=lead.decision_maker_phone)
            if excluded & exclusion_index:continue
            key=host(lead.website) or company_key(lead.business_name)
            if key in seen: continue
            seen.add(key)
            if len(rows)-1 >= int(payload.get('limit') or 200): break
            for field,item in checks.get('contact_evidence',{}).items():
                audit.append([lead.business_name,field,item.get('value'),item.get('source_url')])
        try:
            analysis = json.loads(lead.enrichment_data or '{}')
        except (TypeError, ValueError):
            analysis = {}
        # Export is read-only: use stored caller notes, do not rewrite leads.
        row={
            "Company Name": lead.business_name or "",
            "Company Website": lead.website or "",
            "Business Email": lead.email or "",
            "Business Phone": phone(lead.phone,lead.country or "") or "",
            "Decision-maker Name": lead.decision_maker_name or "",
            "Decision-maker Job Title": lead.decision_maker_title or "",
            "Decision-maker Email": lead.decision_maker_email or "",
            "Decision-maker Phone": phone(lead.decision_maker_phone,lead.country or "") or "",
            "Caller Name": "",
            "Remarks": "",
            "LinkedIn Profile": lead.linkedin_profile or "",
            "Note": lead.notes or "",
            "Hiring Status (Hiring / Not Hiring / Unknown)": lead.hiring_status or "Unknown",
            "Column 13": "",
            "Column 14": "",
            "Column 15": "",
        }
        if caller:
            for key,label in [('business_phone','Business Phone'),('business_email','Business Email'),
                              ('decision_maker_phone','Decision-maker Phone'),('decision_maker_email','Decision-maker Email')]:
                if key not in decision.fields:row[label]=''
            row['Note']='Research only. Screening required. '+decision.tier
        elif contact_only and not strict:
            # The contact gate does not prove additional company fields.
            if assess(lead,checks)['status']!='qualified':
                row['Business Phone']=row['Business Email']=''
        row={h:row[h] for h in headers}
        rows.append([row[h] for h in headers])
        # CSV remains an optional compatibility export. Protect spreadsheet
        # clients from formula injection; XLSX cells are always literal text.
        writer.writerow({k:("'"+v if isinstance(v,str) and v[:1] in ('=','+','-','@','\t','\r') else v) for k,v in row.items()})
    if file_format=='xlsx':
        sheets=[("Research only - do not call",rows)]
        if strict or contact_only or caller: sheets.append(("Source evidence",audit))
        return StreamingResponse(iter([workbook(sheets)]),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition":f"attachment; filename=research_only_job_{job_id}.xlsx"})
    filename = f"research_only_job_{job_id}.csv"
    return StreamingResponse(iter([stream.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={filename}"})


@router.get("/targets")
def get_default_targets():
    """Return all pre-configured target markets across all platforms."""
    return DEFAULT_TARGETS
