"""Research-provider health and website enrichment endpoints."""
import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db, Lead
from scrapers.providers import provider_status, crawl_with_fallback
from research.normalization import identity_keys

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/providers")
def providers():
    return {"providers": provider_status(), "mode": "research-only"}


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
