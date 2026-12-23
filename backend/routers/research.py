"""Research-provider health and website enrichment endpoints."""
import json
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from sqlalchemy.orm import Session

from database import get_db, Lead, ScrapeJob
from scrapers.providers import provider_status, crawl_with_fallback
from research.normalization import identity_keys
from research.pipeline import process_pending_leads, process_job_leads

router = APIRouter(prefix="/api/research", tags=["research"])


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
