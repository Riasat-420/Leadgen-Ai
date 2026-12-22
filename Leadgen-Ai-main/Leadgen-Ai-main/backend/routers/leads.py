"""
Leads Router — CRUD operations for the leads database.
"""
import json
import csv
import io
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db, Lead, OutreachLog, SessionLocal
from scrapers.website_checker import check_website, score_lead
from research.enricher import enrich_business
from ai.analyzer import analyze_lead, generate_messages

router = APIRouter(prefix="/api/leads", tags=["leads"])


# ── Pydantic Schemas ───────────────────────────────────────

class LeadStatusUpdate(BaseModel):
    status: str
    notes: Optional[str] = None
    email: Optional[str] = None
    reply_text: Optional[str] = None
    reply_received: Optional[bool] = None


class ResearchRequest(BaseModel):
    use_firecrawl: bool = False
    browser_fallback: bool = True


def _lead_to_dict(lead: Lead) -> dict:
    return {
        "id": lead.id,
        "business_name": lead.business_name,
        "category": lead.category,
        "phone": lead.phone,
        "email": lead.email,
        "website": lead.website,
        "address": lead.address,
        "city": lead.city,
        "country": lead.country,
        "region": lead.region,
        "source": lead.source,
        "caller_name": lead.caller_name,
        "remarks": lead.remarks,
        "decision_maker_name": lead.decision_maker_name,
        "decision_maker_title": lead.decision_maker_title,
        "decision_maker_email": lead.decision_maker_email,
        "decision_maker_phone": lead.decision_maker_phone,
        "contact_type": lead.contact_type,
        "verification_status": lead.verification_status,
        "last_verified_at": lead.last_verified_at.isoformat() if lead.last_verified_at else None,
        "social_links": lead.social_links,
        "source_urls": lead.source_urls,
        "research_evidence": lead.research_evidence,
        "hiring_status": lead.hiring_status or "Unknown",
        "hiring_role": lead.hiring_role,
        "hiring_source_url": lead.hiring_source_url,
        "hiring_found_at": lead.hiring_found_at.isoformat() if lead.hiring_found_at else None,
        "hiring_evidence": lead.hiring_evidence,
        "google_rating": lead.google_rating,
        "review_count": lead.review_count,
        "maps_url": lead.maps_url,
        "has_website": lead.has_website,
        "website_loads": lead.website_loads,
        "has_ssl": lead.has_ssl,
        "load_time_ms": lead.load_time_ms,
        "mobile_friendly": lead.mobile_friendly,
        "has_whatsapp": lead.has_whatsapp,
        "has_contact_form": lead.has_contact_form,
        "has_google_analytics": lead.has_google_analytics,
        "seo_score": lead.seo_score,
        "page_title": lead.page_title,
        "meta_description": lead.meta_description,
        "ai_analysis": lead.ai_analysis,
        "lead_score": lead.lead_score,
        "score_reason": lead.score_reason,
        "pitch_angle": lead.pitch_angle,
        "issues_found": json.loads(lead.issues_found) if lead.issues_found else [],
        "opportunities": json.loads(lead.opportunities) if lead.opportunities else [],
        "cold_email_subject": lead.cold_email_subject,
        "cold_email_body": lead.cold_email_body,
        "whatsapp_message": lead.whatsapp_message,
        "followup_1": lead.followup_1,
        "followup_2": lead.followup_2,
        "status": lead.status,
        "emails_sent": lead.emails_sent,
        "last_contacted": lead.last_contacted.isoformat() if lead.last_contacted else None,
        "next_followup": lead.next_followup.isoformat() if lead.next_followup else None,
        "reply_received": lead.reply_received,
        "reply_text": lead.reply_text,
        "notes": lead.notes,
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
        "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
    }


# ── Endpoints ──────────────────────────────────────────────

@router.get("")
def list_leads(
    db: Session = Depends(get_db),
    status: Optional[str] = Query(None),
    city: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    min_score: Optional[float] = Query(None),
    search: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    country: Optional[str] = Query(None),
    region: Optional[str] = Query(None),
    hiring_status: Optional[str] = Query(None),
    contact_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    q = db.query(Lead)
    if status:
        q = q.filter(Lead.status == status)
    if city:
        q = q.filter(Lead.city.ilike(f"%{city}%"))
    if category:
        q = q.filter(Lead.category.ilike(f"%{category}%"))
    if min_score is not None:
        q = q.filter(Lead.lead_score >= min_score)
    if source:
        q = q.filter(Lead.source == source)
    if country:
        q = q.filter(Lead.country.ilike(f"%{country}%"))
    if region:
        q = q.filter(Lead.region.ilike(f"%{region}%"))
    if hiring_status:
        q = q.filter(Lead.hiring_status == hiring_status)
    if contact_type:
        q = q.filter(Lead.contact_type == contact_type)
    if search:
        q = q.filter(
            Lead.business_name.ilike(f"%{search}%")
            | Lead.address.ilike(f"%{search}%")
            | Lead.email.ilike(f"%{search}%")
        )

    total = q.count()
    leads = (
        q.order_by(Lead.lead_score.desc(), Lead.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "leads": [_lead_to_dict(l) for l in leads],
    }


EXPORT_COLUMNS = [
    ("Company Name", "business_name"), ("Company Website", "website"),
    ("Business Email", "email"), ("Business Phone", "phone"),
    ("Decision-maker Name", "decision_maker_name"), ("Decision-maker Job Title", "decision_maker_title"),
    ("Decision-maker Email", "decision_maker_email"), ("Decision-maker Phone", "decision_maker_phone"),
    ("Caller Name", "caller_name"), ("Remarks", "remarks"), ("LinkedIn Profile", "social_links"),
    ("Note", "research_evidence"), ("Hiring Status (Hiring / Not Hiring / Unknown)", "hiring_status"),
]


@router.get("/export.csv")
def export_leads(
    db: Session = Depends(get_db), city: Optional[str] = None, country: Optional[str] = None,
    region: Optional[str] = None, category: Optional[str] = None, source: Optional[str] = None,
    hiring_status: Optional[str] = None, contact_type: Optional[str] = None, search: Optional[str] = None,
):
    """Export all or filtered leads with a stable Excel/Sheets-friendly schema."""
    query = db.query(Lead)
    filters = ((Lead.city, city), (Lead.country, country), (Lead.region, region),
               (Lead.category, category), (Lead.source, source),
               (Lead.hiring_status, hiring_status), (Lead.contact_type, contact_type))
    for column, value in filters:
        if value:
            query = query.filter(column.ilike(f"%{value}%") if column not in (Lead.source, Lead.hiring_status, Lead.contact_type) else column == value)
    if search:
        query = query.filter(Lead.business_name.ilike(f"%{search}%") | Lead.email.ilike(f"%{search}%"))
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow([label for label, _ in EXPORT_COLUMNS])
    for lead in query.order_by(Lead.created_at.desc()).all():
        writer.writerow([getattr(lead, field, "") or "" for _, field in EXPORT_COLUMNS])
    output.seek(0)
    return StreamingResponse(iter(["\ufeff", output.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=leadgen-leads.csv"})


def _do_research(lead_id: int, use_firecrawl: bool, browser_fallback: bool):
    db = SessionLocal()
    try:
        lead = db.query(Lead).filter(Lead.id == lead_id).first()
        if not lead:
            return
        data = {column.name: getattr(lead, column.name) for column in Lead.__table__.columns}
        enriched = enrich_business(data, enrich_decision_makers=True, detect_hiring=True,
                                   find_social_links=True, use_firecrawl=use_firecrawl,
                                   browser_fallback=browser_fallback)
        fields = ("caller_name", "remarks", "decision_maker_name", "decision_maker_title",
                  "decision_maker_email", "decision_maker_phone", "contact_type",
                  "verification_status", "last_verified_at", "social_links", "source_urls",
                  "research_evidence", "hiring_status", "hiring_role", "hiring_source_url",
                  "hiring_found_at", "hiring_evidence", "email", "phone")
        for field in fields:
            if field in enriched and hasattr(lead, field):
                value = enriched[field]
                if field in ("source_urls", "research_evidence") and isinstance(value, list):
                    value = "\n".join(value)
                setattr(lead, field, value)
        db.commit()
    except Exception as exc:
        print(f"[Research] Error for lead {lead_id}: {exc}")
    finally:
        db.close()


@router.post("/{lead_id}/research")
def research_lead(lead_id: int, request: ResearchRequest, background_tasks: BackgroundTasks,
                  db: Session = Depends(get_db)):
    """Research one lead's public decision-maker and contact evidence."""
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    background_tasks.add_task(_do_research, lead_id, request.use_firecrawl, request.browser_fallback)
    return {"message": "Decision-maker research started", "lead_id": lead_id}


@router.get("/{lead_id}")
def get_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    logs = (
        db.query(OutreachLog)
        .filter(OutreachLog.lead_id == lead_id)
        .order_by(OutreachLog.sent_at.desc())
        .all()
    )
    data = _lead_to_dict(lead)
    data["outreach_logs"] = [
        {
            "id": l.id,
            "message_type": l.message_type,
            "message_subject": l.message_subject,
            "message_body": l.message_body,
            "sent_at": l.sent_at.isoformat() if l.sent_at else None,
            "status": l.status,
            "follow_up_number": l.follow_up_number,
        }
        for l in logs
    ]
    return data


@router.patch("/{lead_id}")
def update_lead(lead_id: int, update: LeadStatusUpdate, db: Session = Depends(get_db)):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if update.status:
        lead.status = update.status
    if update.notes is not None:
        lead.notes = update.notes
    if update.email is not None:
        lead.email = update.email
    if update.reply_text is not None:
        lead.reply_text = update.reply_text
    if update.reply_received is not None:
        lead.reply_received = update.reply_received
        if update.reply_received:
            lead.status = "replied"
    db.commit()
    return _lead_to_dict(lead)


@router.delete("/{lead_id}")
def delete_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    db.delete(lead)
    db.commit()
    return {"message": "Lead deleted"}


def _do_analyze(lead_id: int):
    """Background: website check + AI analysis + scoring."""
    db = SessionLocal()
    try:
        lead = db.query(Lead).filter(Lead.id == lead_id).first()
        if not lead:
            return

        lead.status = "analyzing"
        db.commit()

        # Website check
        website_data = {}
        if lead.has_website and lead.website:
            website_data = check_website(lead.website)
            lead.website_loads        = website_data.get("website_loads")
            lead.has_ssl              = website_data.get("has_ssl")
            lead.load_time_ms         = website_data.get("load_time_ms")
            lead.mobile_friendly      = website_data.get("mobile_friendly")
            lead.has_whatsapp         = website_data.get("has_whatsapp")
            lead.has_contact_form     = website_data.get("has_contact_form")
            lead.has_google_analytics = website_data.get("has_google_analytics")
            lead.seo_score            = website_data.get("seo_score")
            lead.page_title           = website_data.get("page_title")
            lead.meta_description     = website_data.get("meta_description")

        # Score
        lead_dict   = {c.name: getattr(lead, c.name) for c in Lead.__table__.columns}
        score, reason = score_lead(lead_dict, website_data)
        lead.lead_score   = score
        lead.score_reason = reason

        # AI analysis
        analysis = analyze_lead({**lead_dict, **website_data})
        lead.issues_found = json.dumps(analysis.get("issues_found", []))
        lead.opportunities= json.dumps(analysis.get("opportunities", []))
        lead.pitch_angle  = analysis.get("pitch_angle", "")
        lead.ai_analysis  = json.dumps(analysis)
        lead.status       = "analyzed"
        db.commit()

    except Exception as e:
        print(f"[Analyze] Error for lead {lead_id}: {e}")
        lead = db.query(Lead).filter(Lead.id == lead_id).first()
        if lead:
            lead.status = "new"
            db.commit()
    finally:
        db.close()


def _do_generate_messages(lead_id: int):
    """Background: generate AI messages for a lead."""
    db = SessionLocal()
    try:
        lead = db.query(Lead).filter(Lead.id == lead_id).first()
        if not lead:
            return
        analysis = json.loads(lead.ai_analysis) if lead.ai_analysis else {}
        lead_dict = {c.name: getattr(lead, c.name) for c in Lead.__table__.columns}
        msgs = generate_messages(lead_dict, analysis)
        lead.cold_email_subject = msgs.get("email_subject")
        lead.cold_email_body    = msgs.get("cold_email")
        lead.whatsapp_message   = msgs.get("whatsapp_message")
        lead.followup_1         = msgs.get("followup_1")
        lead.followup_2         = msgs.get("followup_2")
        lead.status             = "message_ready"
        db.commit()
    except Exception as e:
        print(f"[MsgGen] Error for lead {lead_id}: {e}")
    finally:
        db.close()



@router.post("/{lead_id}/analyze")
def analyze_lead_endpoint(
    lead_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    
    # Synchronously set to analyzing for instant front-end polling detection
    lead.status = "analyzing"
    db.commit()
    
    background_tasks.add_task(_do_analyze, lead_id)
    return {"message": "Analysis started", "lead_id": lead_id}


@router.post("/{lead_id}/generate-messages")
def generate_messages_endpoint(
    lead_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if not lead.ai_analysis:
        raise HTTPException(status_code=400, detail="Run analysis first")
    
    # Synchronously set to generating for instant front-end polling detection
    lead.status = "generating"
    db.commit()
    
    background_tasks.add_task(_do_generate_messages, lead_id)
    return {"message": "Message generation started", "lead_id": lead_id}
