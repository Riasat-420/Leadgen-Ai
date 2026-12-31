"""Research-provider health and website enrichment endpoints."""
import json
import threading
from uuid import uuid4
from typing import Optional
from pydantic import BaseModel, Field
from sqlalchemy import or_, and_
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query, UploadFile, File
from sqlalchemy.orm import Session

from database import get_db, Lead, ScrapeJob, Setting
from scrapers.providers import provider_status, crawl_with_fallback
from research.normalization import identity_keys
from research.qualification import tracker_exclusions
from research.niche_profiles import all_profiles,get_profile,registry as niche_registry
from research.research_cache import CACHE
from research.pipeline import process_pending_leads, process_job_leads, process_existing_leads

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/niches")
def niche_profiles(db: Session=Depends(get_db)):
    item=db.query(Setting).filter_by(key='tracker_exclusion_metadata_v5').first()
    metadata=json.loads(item.value or '{}') if item else {}
    from research.niche_profiles import tracker_profiles
    profiles=all_profiles()
    seen={p['name'] for p in profiles}
    profiles.extend(p for p in tracker_profiles(metadata.get('tabs',[])) if p['name'] not in seen)
    return {"profiles":profiles,"tracker_snapshot":metadata or {"mode":"not_imported"},"cache":CACHE.stats(),"paid":False}

@router.get("/niches/metrics")
def niche_metrics(db: Session=Depends(get_db)):
    from collections import Counter
    from research.dashboard_quality import classify
    from research.tracker_master import enabled as master_enabled, MASTER_SOURCE
    master_mode=master_enabled(db)
    groups={}
    cols=(Lead.category,Lead.country,Lead.city,Lead.address,Lead.source,Lead.status,Lead.research_status,Lead.qualification_status,Lead.research_checks,Lead.decision_maker_name,Lead.decision_maker_title,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone,Lead.website,Lead.business_name)
    for row in db.query(*cols).yield_per(500):
        profile=get_profile(row.category)['name']
        counts=groups.setdefault(profile,Counter())
        if master_mode and row.source!=MASTER_SOURCE:
            counts['staging']+=1
            continue
        counts['saved']+=1
        view=classify(row);tier=view['tier'];counts['dashboard_'+tier]+=1;counts['dashboard_agency_qualified']+=int(view.get('agency_qualified',False))
        counts['completed']+=int(row.research_status=='completed')
        counts['qualified_v5']+=int(view['full_evidence_verified'])
        try:checks=json.loads(row.research_checks or '{}')
        except ValueError:checks={}
        run=checks.get('run_metrics',{})
        counts['contact_qualified_v6']+=int(view['evidence_verified'])
        counts['full_contact_quality']+=int(view['full_evidence_verified'])
        counts['new_contact_eligible']+=int(row.source!='google_sheet_import' and view['evidence_verified'] and checks.get('new_export_eligible') is True)
        if run.get('revision') in (5,6):
            counts['checked_v5']+=1
            counts['checked_v6']+=int(run.get('revision')==6)
            counts['elapsed_seconds']+=float(run.get('elapsed_seconds') or 0)
            counts['directory_fields_added']+=len(checks.get('directory_research',{}).get('new_fields') or [])
            fields=checks.get('contact_evidence',{})
            for key in ('decision_maker_name','decision_maker_email','decision_maker_phone','business_email','business_phone'):
                counts['missing_'+key]+=int(key not in fields)
    for values in groups.values():
        if values.get('checked_v5'):
            values['mean_seconds_per_checked']=round(values['elapsed_seconds']/values['checked_v5'],2)
    return {"counts":{k:dict(v) for k,v in groups.items()},"cache":CACHE.stats(),"paid":False}

@router.get("/providers")
def providers():
    return {"providers": provider_status(), "mode": "research-only"}


@router.post("/backfill")
def backfill_research(background_tasks: BackgroundTasks,
                      limit: int = Query(100, ge=1, le=1000)):
    """Run the mandatory research pass for older leads not yet enriched."""
    background_tasks.add_task(process_pending_leads, limit)
    return {"status": "started", "limit": limit,
            "message": "Pending leads are being researched and will appear in the feed when complete."}


@router.post("/jobs/{job_id}/backfill")
def backfill_job_research(job_id: int, background_tasks: BackgroundTasks,
                          force: bool = Query(False), db: Session = Depends(get_db)):
    """Retry failed research for one job, or refresh all its leads when forced."""
    job = db.get(ScrapeJob, job_id)
    if not job:
        raise HTTPException(404, "Scrape job not found")
    background_tasks.add_task(process_job_leads, job_id,
                              json.loads(job.task_payload or '{}').get('mode') == 'qualified', force)
    return {"status": "started", "job_id": job_id, "force": force}


@router.get("/dedupe")
def duplicate_preview(apply: bool = False, db: Session = Depends(get_db)):
    """Preview duplicates; apply=true merges only blank fields then removes copies."""
    leads = db.query(Lead).order_by(Lead.created_at.asc(), Lead.id.asc()).all()
    seen = {}
    groups = []
    for lead in leads:
        match = next((seen[key] for key in identity_keys(lead) if key in seen), None)
        if match is None:
            for key in identity_keys(lead):
                seen[key] = lead
            continue
        groups.append({"canonical_id": match.id, "duplicate_id": lead.id,
                       "canonical_name": match.business_name, "duplicate_name": lead.business_name})
        if apply:
            for field in ("website", "phone", "email", "address", "decision_maker_name",
                          "decision_maker_title", "decision_maker_email", "linkedin_profile",
                          "notes", "research_sources", "enrichment_data"):
                if not getattr(match, field) and getattr(lead, field):
                    setattr(match, field, getattr(lead, field))
            db.delete(lead)
    if apply:
        db.commit()
    return {"apply": apply, "duplicate_count": len(groups), "groups": groups}


@router.post("/leads/{lead_id}/website")
async def enrich_website(lead_id: int, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    if not lead.website:
        raise HTTPException(400, "This lead has no website")
    result = await crawl_with_fallback(lead.website)
    lead.website_data = json.dumps(result, ensure_ascii=False)
    lead.crawl_status = result.get("status", "completed")
    urls = [lead.website]
    if result.get("pages"):
        urls.extend(page.get("url") for page in result["pages"] if page.get("url"))
    lead.research_sources = json.dumps(list(dict.fromkeys(urls)), ensure_ascii=False)
    db.commit()
    return {"lead_id": lead.id, "provider": result.get("provider", "local"),
            "status": result.get("status"), "sources": urls,
            "emails": result.get("emails", []), "phones": result.get("phones", [])}

@router.post("/tracker-exclusions")
async def import_tracker_exclusions(file: UploadFile=File(...), db: Session=Depends(get_db)):
    """Import a user-provided tracker snapshot as a deduplication index.
    Never update or delete existing leads, or send tracker data outside this app.
    """
    import csv, io
    from zipfile import ZipFile
    data=await file.read(16*1024*1024+1)
    if len(data)>16*1024*1024: raise HTTPException(400,"Tracker file exceeds 16 MB")
    filename=(file.filename or "").lower()
    keys=set(); total=0; tabs=[]
    try:
        if filename.endswith(".xlsx"):
            from openpyxl import load_workbook
            with ZipFile(io.BytesIO(data)) as archive:
                if sum(i.file_size for i in archive.infolist())>128*1024*1024: raise ValueError("Uncompressed workbook too large")
            book=load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
            try:
                excluded={str(x).strip().casefold() for x in niche_registry().get('tracker',{}).get('exclude_tabs',[])}
                for sheet in book.worksheets:
                    if sheet.title.strip().casefold() in excluded or get_profile(sheet.title).get("enabled",True) is False:continue
                    found,count=tracker_exclusions(sheet.iter_rows(values_only=True))
                    if count:tabs.append(sheet.title)
                    keys.update(found); total+=count
            finally: book.close()
        elif filename.endswith(".csv"):
            found,total=tracker_exclusions(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
            keys.update(found)
        else: raise ValueError("Select an XLSX or CSV tracker export")
    except Exception as exc:
        raise HTTPException(400,"Could not read the tracker: "+str(exc)[:200])
    if not keys: raise HTTPException(400,"No matching Company Name and Business Phone/Website columns found")
    # Separate current membership from the legacy additive safety index.
    from routers.callers import digest
    current=sorted(keys)
    db.merge(Setting(key='tracker_current_keys',value=json.dumps(current)))
    item=db.query(Setting).filter_by(key="tracker_exclusion_keys_v2").first()
    if item:
        previous=set(json.loads(item.value or "[]"))
        keys.update(previous)
        item.value=json.dumps(sorted(keys))
    else: db.add(Setting(key="tracker_exclusion_keys_v2",value=json.dumps(sorted(keys))))
    from datetime import datetime,timezone
    metadata={'snapshot_id':digest(current),'current_keys':len(current),'imported_at':datetime.now(timezone.utc).isoformat(),'records_read':total,'exclusion_keys':len(keys),'tabs':tabs,'mode':'local_hashed_snapshot'}
    meta=db.query(Setting).filter_by(key='tracker_exclusion_metadata_v5').first()
    if meta:meta.value=json.dumps(metadata)
    else:db.add(Setting(key='tracker_exclusion_metadata_v5',value=json.dumps(metadata)))
    db.commit()
    return metadata

# Qualification runs are intentionally bounded and use the same zero-credit
# pipeline as new scrapes. Status is separate from saved lead/caller status.
_existing_lock=threading.Lock()
_existing_runs={}

class ExistingQualificationRequest(BaseModel):
    lead_ids: list[int]=Field(default_factory=list,max_length=100)
    job_id: Optional[int]=None
    limit: int=Field(default=100,ge=1,le=100)
    category: str=Field(default="",max_length=200)
    city: str=Field(default="",max_length=200)
    country: str=Field(default="",max_length=120)

def _execute_existing(run_id,ids,target):
    def progress(result):
        with _existing_lock:
            run=_existing_runs[run_id]
            run["processed"]+=1
            if isinstance(result,dict):
                outcome=result.get("outcome","review")
                run[outcome]+=1
                added=result.get("fields_added",[])
                run["improved"]+=bool(added)
                run["fields_added"]+=len(added)
                run["new_verified_fields"]+=result.get("verified",0)
                run["reused_evidence_fields"]+=result.get("reused",0)
                run["retryable"]+=bool(result.get("retryable"))
                run["promoted"]+=result.get("before_tier")=="needs_review" and result.get("after_tier") in ("qualified","fully_enriched")
                for field in added:run["field_counts"][field]=run["field_counts"].get(field,0)+1
                if result.get("outcome")=="review" and result.get("retryable"):run["provider_review"]+=1
            else:run[result]+=1
    try:
        process_existing_leads(ids,target,progress)
        with _existing_lock: _existing_runs[run_id]["status"]="complete"
    except Exception:
        with _existing_lock: _existing_runs[run_id]["status"]="failed"

@router.post("/qualify-existing")
def qualify_existing(req: ExistingQualificationRequest, background_tasks: BackgroundTasks, db: Session=Depends(get_db)):
    from research.existing_v7 import prioritized
    from research.dashboard_quality import classify,parse_checks
    from research.tracker_master import enabled as master_enabled,MASTER_SOURCE
    from research.niche_profiles import get_profile
    from datetime import datetime,timedelta
    query=db.query(Lead)
    if req.lead_ids:
        query=query.filter(Lead.id.in_(req.lead_ids))
    else:
        query=query.filter(or_(Lead.qualification_status.is_(None),Lead.qualification_status!="rejected"))
        if master_enabled(db):query=query.filter(Lead.source==MASTER_SOURCE)
    if req.job_id is not None:query=query.filter(Lead.scrape_job_id==req.job_id)
    rows=query.all()
    if not req.lead_ids:
        if req.category:
            requested=get_profile(req.category)["name"]
            rows=[x for x in rows if not x.category or get_profile(x.category)["name"]==requested]
        if req.city and req.city.casefold() not in ("uk","united kingdom","nationwide"):
            rows=[x for x in rows if req.city.casefold() in str(x.city or x.address or "").casefold()]
        cutoff=datetime.utcnow()-timedelta(minutes=20)
        def eligible(x):
            c=parse_checks(x)
            return c.get("existing_qualification_revision") not in (7,71) or (c.get("retryable_provider_failure") and (not x.research_completed_at or x.research_completed_at<cutoff))
        rows=[x for x in rows if eligible(x) and x.research_status!="researching" and classify(x)["tier"]!="fully_enriched"]
        rows.sort(key=lambda x:(classify(x)["tier"]!="needs_review",prioritized(x)))
    ids=[x.id for x in rows[:req.limit]]
    if not ids: raise HTTPException(400,"No unchecked matching leads. Select individual rows to recheck earlier results.")
    target={k:v.strip() for k,v in (("category",req.category),("city",req.city),("country",req.country)) if v.strip()}
    with _existing_lock:
        if any(run["status"]=="running" for run in _existing_runs.values()):
            raise HTTPException(409,"An existing-lead qualification run is already active.")
        for key in list(_existing_runs)[:-10]:
            if _existing_runs[key]["status"]!="running": del _existing_runs[key]
        run_id=uuid4().hex
        _existing_runs[run_id]={"run_id":run_id,"status":"running","total":len(ids),"processed":0,"qualified":0,"contact_qualified":0,"review":0,"failed":0,"missing":0,"improved":0,"fields_added":0,"new_verified_fields":0,"reused_evidence_fields":0,"retryable":0,"promoted":0,"provider_review":0,"field_counts":{},"paid":False,"revision":71}
    background_tasks.add_task(_execute_existing,run_id,ids,target)
    return dict(_existing_runs[run_id])

@router.get("/qualify-existing/{run_id}")
def existing_qualification_status(run_id: str):
    with _existing_lock:
        if run_id not in _existing_runs: raise HTTPException(404,"Run not found; refresh saved lead status.")
        return dict(_existing_runs[run_id])

@router.get("/evidence/status")
def evidence_status(db: Session=Depends(get_db)):
    from research.evidence_ledger import metrics
    return metrics(db)
