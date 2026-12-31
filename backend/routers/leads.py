"""
Leads Router — CRUD operations for the leads database.
"""
import json
import csv
import io
import math
import re
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, func

from database import get_db, Lead, OutreachLog, SessionLocal
from database import get_setting
from research.dashboard_quality import classify as dashboard_classify
from research.tracker_master import enabled as master_enabled, restrict as master_restrict
from scrapers.website_checker import check_website, score_lead
from ai.analyzer import analyze_lead, generate_messages

router = APIRouter(prefix="/api/leads", tags=["leads"])


def _json_response_safe(value):
    """Replace non-finite provider values so strict JSON responses remain valid."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_response_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_response_safe(item) for item in value]
    return value


@router.post('/{lead_id}/crawl-website')
async def crawl_lead_website(lead_id: int, db: Session = Depends(get_db)):
    from scrapers.site_crawler import apply_crawl
    from scrapers.providers import crawl_with_fallback
    lead=db.get(Lead,lead_id)
    if not lead: raise HTTPException(404,'Lead not found')
    if not lead.website: raise HTTPException(400,'This lead has no website')
    result=await crawl_with_fallback(lead.website)
    apply_crawl(lead,result)
    db.commit()
    return {'lead_id':lead.id, **result}


@router.post("/{lead_id}/research-decision-maker")
async def research_decision_maker(lead_id: int, db: Session = Depends(get_db)):
    """Re-run the free evidence pass; configured paid keys are not used."""
    from research.pipeline import enrich_lead
    lead=db.get(Lead,lead_id)
    if not lead: raise HTTPException(404,'Lead not found')
    result=await enrich_lead(lead,db,qualified_mode=True,preserve_status=True)
    decision=result.get('checks',{}).get('decision_maker',{})
    return {'lead_id':lead.id,'provider':decision.get('provider'),'evidence':decision.get('evidence',[]),
            'errors':decision.get('errors',[]),'openai_research':None,'qualification_status':lead.qualification_status}


# ── Pydantic Schemas ───────────────────────────────────────

class LeadStatusUpdate(BaseModel):
    status: str
    notes: Optional[str] = None
    email: Optional[str] = None
    reply_text: Optional[str] = None
    reply_received: Optional[bool] = None


class QualificationUpdate(BaseModel):
    status: str
    reason: Optional[str] = None


class LeadSheetUpdate(BaseModel):
    business_name: Optional[str] = None
    website: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    decision_maker_name: Optional[str] = None
    decision_maker_title: Optional[str] = None
    decision_maker_email: Optional[str] = None
    decision_maker_phone: Optional[str] = None
    caller_name: Optional[str] = None
    remarks: Optional[str] = None
    linkedin_profile: Optional[str] = None
    notes: Optional[str] = None
    hiring_status: Optional[str] = None


@router.patch("/{lead_id}/qualification")
def update_qualification(lead_id: int, update: QualificationUpdate, db: Session = Depends(get_db)):
    if update.status not in {"needs_review", "qualified", "contact_qualified", "rejected"}:
        raise HTTPException(status_code=400, detail="Invalid qualification status")
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if update.status == "qualified":
        from research.qualification import assess
        checks=json.loads(lead.research_checks or '{}')
        result=assess(lead,checks)
        if lead.research_status!='completed' or result['status']!='qualified':
            raise HTTPException(400, 'Qualification requires verified evidence: '+'; '.join(result['reasons']))
    if update.status == "contact_qualified":
        from research.contact_v6 import contact_assess
        result=contact_assess(lead,json.loads(lead.research_checks or "{}"))
        if lead.research_status!="completed" or result["status"]!="contact_qualified":raise HTTPException(400,"Verified decision-maker contact required: "+"; ".join(result["reasons"]))
    if update.status in ('needs_review','rejected'):
        checks=json.loads(lead.research_checks or '{}')
        checks['new_export_eligible']=False
        lead.research_checks=json.dumps(checks)
    lead.qualification_status = update.status
    lead.qualification_reason = (update.reason or "").strip() or None
    db.commit()
    return {"id": lead.id, "qualification_status": lead.qualification_status,
            "qualification_reason": lead.qualification_reason}


@router.patch("/{lead_id}/sheet-row")
def update_lead_sheet_row(lead_id: int, update: LeadSheetUpdate, db: Session = Depends(get_db)):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    changes = update.model_dump(exclude_unset=True)
    if "hiring_status" in changes:
        status = (changes["hiring_status"] or "Unknown").strip().casefold()
        allowed = {"hiring": "Hiring", "not hiring": "Not Hiring", "unknown": "Unknown"}
        if status not in allowed:
            raise HTTPException(status_code=400, detail="Hiring status must be Hiring, Not Hiring, or Unknown")
        changes["hiring_status"] = allowed[status]
    for field, value in changes.items():
        setattr(lead, field, value.strip() if isinstance(value, str) else value)
    if set(changes)&{'business_name','website','email','phone','decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone'}:
        lead.qualification_status='needs_review'
        lead.qualification_reason='Contact edited; repeat evidence verification before qualifying.'
        checks=json.loads(lead.research_checks or '{}')
        checks['new_export_eligible']=False
        if set(changes)&{'business_name','website'}:checks.setdefault('fit',{})['identity']=False
        lead.research_checks=json.dumps(checks)
    db.commit()
    db.refresh(lead)
    return _lead_to_dict(lead)


def _lead_to_dict(lead: Lead) -> dict:
    return _json_response_safe({
        "id": lead.id,
        "business_name": lead.business_name,
        "category": lead.category,
        "phone": lead.phone,
        "email": lead.email,
        "decision_maker_name": lead.decision_maker_name,
        "decision_maker_title": lead.decision_maker_title,
        "decision_maker_email": lead.decision_maker_email,
        "decision_maker_phone": lead.decision_maker_phone,
        "linkedin_profile": lead.linkedin_profile,
        "caller_name": lead.caller_name,
        "remarks": lead.remarks,
        "hiring_status": lead.hiring_status or "Unknown",
        "hiring_details": lead.hiring_details,
        "source_urls": lead.source_urls,
        "crawl_status": lead.crawl_status,
        "website_data": json.loads(lead.website_data) if lead.website_data else None,
        "website": lead.website,
        "address": lead.address,
        "city": lead.city,
        "country": lead.country,
        "source": lead.source,
        "scrape_job_id": lead.scrape_job_id,
        "qualification_status": lead.qualification_status or "needs_review",
        "dashboard_quality": dashboard_classify(lead),
        "qualification_reason": lead.qualification_reason,
        "enrichment_data": json.loads(lead.enrichment_data) if lead.enrichment_data else None,
        "enrichment_confidence": lead.enrichment_confidence,
        "research_sources": json.loads(lead.research_sources) if lead.research_sources else [],
        "research_status": lead.research_status or "pending",
        "research_checks": json.loads(lead.research_checks) if lead.research_checks else {},
        "research_completed_at": lead.research_completed_at.isoformat() if lead.research_completed_at else None,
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
    })


@router.post("/import-csv")
async def import_leads_csv(file: UploadFile = File(...), db: Session = Depends(get_db)):
    required = ["Company Name", "Company Website", "Business Email", "Business Phone",
                "Decision-maker Name", "Decision-maker Job Title", "Decision-maker Email",
                "Decision-maker Phone", "LinkedIn Profile", "Note",
                "Hiring Status (Hiring / Not Hiring / Unknown)"]
    try:
        data=await file.read(16*1024*1024+1)
        if len(data)>16*1024*1024: raise HTTPException(400,"File exceeds 16 MB")
        if (file.filename or '').lower().endswith('.xlsx'):
            from openpyxl import load_workbook
            from zipfile import ZipFile
            with ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist())>128*1024*1024: raise HTTPException(400,"Workbook too large")
            book=load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
            try:
                sheet=book.worksheets[0]
                buf=io.StringIO(); writer=csv.writer(buf); writer.writerows(sheet.iter_rows(values_only=True))
                content=buf.getvalue()
            finally: book.close()
        else: content=data.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            raise HTTPException(status_code=400, detail="CSV header row is missing")
        reader.fieldnames = [(name or '').strip() for name in reader.fieldnames]
        aliases = {
            'Company Name':['company','business','business name','organisation','organization','practice','agency'],
            'Company Website':['website','url','company url','business website'],
            'Category':['niche','sector','industry','business category'],
            'City':['town','location','region'],
            'Country':['country','nation'],
            'Business Email':['email','general email','company email'],
            'Business Phone':['phone','telephone','company phone'],
            'Decision-maker Name':['decision maker','contact name','owner name','director name'],
            'Decision-maker Job Title':['job title','role','position','decision maker title'],
            'Decision-maker Email':['contact email','direct email'],
            'Decision-maker Phone':['contact phone','direct phone'],
            'Caller Name':['caller','assigned caller','owner'],
            'Remarks':['remark','status','call status'],
            'LinkedIn Profile':['linkedin','linkedin url','linkedin profile url'],
            'Note':['notes','description','business notes','research notes'],
            'Hiring Status (Hiring / Not Hiring / Unknown)':['hiring status','hiring','recruiting status'],
        }
        def header_key(value):
            return re.sub(r'[^a-z0-9]+','',value.casefold())
        source_headers={header_key(h):h for h in reader.fieldnames}
        header_map={}
        for canonical in required + ['Caller Name','Remarks','Category','City','Country']:
            candidates=[canonical,*aliases.get(canonical,[])]
            found=next((source_headers[header_key(v)] for v in candidates if header_key(v) in source_headers),None)
            if found:header_map[canonical]=found
        if 'Company Name' not in header_map:
            raise HTTPException(status_code=400,detail='Could not match a company name column. Rename it to Company Name and retry.')
        created = updated = skipped = 0
        row_errors = []
        for row_num, row in enumerate(reader, start=2):
            def mapped(column):
                return row.get(header_map.get(column,'')) if header_map.get(column) else None
            name = (mapped("Company Name") or "").strip()
            if not name:
                skipped += 1
                continue
            status = (mapped("Hiring Status (Hiring / Not Hiring / Unknown)") or "Unknown").strip()
            if status.lower() not in {"hiring", "not hiring", "unknown"}:
                row_errors.append({"row": row_num, "error": f"Invalid hiring status: {status}"})
                continue
            def val(column):
                value = (mapped(column) or "").strip()
                return value or None
            website = val("Company Website")
            note = val("Note")
            remarks = val("Remarks")
            urls = re.findall(r"https?://[^\s,;<>]+", note or "")
            normalized = re.sub(r"[^a-z0-9]+", "", name.casefold())
            existing = next((lead for lead in db.query(Lead).filter(Lead.business_name == name).all()
                             if re.sub(r"[^a-z0-9]+", "", lead.business_name.casefold()) == normalized), None)
            lead = existing or Lead(business_name=name)
            incoming={"website":website,"email":val("Business Email"),"phone":val("Business Phone"),
                      "decision_maker_name":val("Decision-maker Name"),"decision_maker_title":val("Decision-maker Job Title"),
                      "decision_maker_email":val("Decision-maker Email"),"decision_maker_phone":val("Decision-maker Phone"),
                      "linkedin_profile":val("LinkedIn Profile"),"caller_name":val("Caller Name"),"remarks":remarks,"notes":note}
            for key,value in incoming.items():
                if value is not None or not existing: setattr(lead,key,value)
            if not existing or status.lower()!="unknown": lead.hiring_status = status.title() if status.lower()!="not hiring" else "Not Hiring"
            if urls or website:
                lead.source_urls="\n".join(dict.fromkeys((lead.source_urls or "").splitlines()+urls+([website] if website else [])))
            if not existing: lead.source="csv_import"
            lead.country = val("Country") or lead.country or "United Kingdom"
            lead.category = val("Category") or lead.category
            lead.city = val("City") or lead.city
            lead.qualification_status='needs_review'
            lead.qualification_reason='Imported contact data requires fresh public verification.'
            lead.research_status='pending'
            lead.research_checks=None
            lead.has_website = bool(lead.website)
            if existing:
                updated += 1
            else:
                db.add(lead)
                created += 1
        db.commit()
        return {"created": created, "updated": updated, "skipped": skipped, "row_errors": row_errors}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Could not import CSV: {exc}")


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
    job_id: Optional[int] = Query(None),
    qualification_status: Optional[str] = Query(None),
    dashboard_tier: Optional[str] = Query(None),
    scope: Optional[str] = Query(None),
    research_status: Optional[str] = Query(None),
    hiring_status: Optional[str] = Query(None),
    sort_by: str = Query("created_at"),
    sort_dir: str = Query("desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    q = db.query(Lead)
    if scope and scope not in ('master','staging','all'):
        raise HTTPException(400,'Invalid lead scope')
    if scope and master_enabled(db):q=master_restrict(q,scope)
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
    if job_id is not None:
        q = q.filter(Lead.scrape_job_id == job_id)
    if hiring_status:
        status_key=hiring_status.strip().casefold()
        if status_key not in ("hiring","not hiring","unknown"):raise HTTPException(400,"Invalid hiring status")
        q=q.filter(func.lower(func.coalesce(Lead.hiring_status,"Unknown"))==status_key)
    if qualification_status:
        v2=Lead.research_checks.like('%"version": 5%')
        if qualification_status=='qualified':
            q=q.filter(Lead.qualification_status=='qualified',v2,Lead.research_status=='completed')
        elif qualification_status=='contact_qualified':
            q=q.filter(Lead.qualification_status.in_(['qualified','contact_qualified']),Lead.research_checks.like('%"version": 6%'),Lead.research_status=='completed')
        elif qualification_status=='needs_review':
            q=q.filter(or_(Lead.qualification_status=='needs_review',
                           and_(Lead.qualification_status=='qualified',or_(Lead.research_checks.is_(None),~v2))))
        else: q=q.filter(Lead.qualification_status==qualification_status)
    # The lead feed is an enriched feed. Raw/researching/blocked records remain
    # in the database for diagnostics but are not surfaced by default.
    if research_status and research_status != "any":
        q = q.filter(Lead.research_status == research_status)
    elif not research_status:
        q = q.filter(Lead.research_status == "completed")
    if search:
        q = q.filter(
            Lead.business_name.ilike(f"%{search}%")
            | Lead.address.ilike(f"%{search}%")
            | Lead.email.ilike(f"%{search}%")
            | Lead.decision_maker_name.ilike(f"%{search}%")
            | Lead.decision_maker_email.ilike(f"%{search}%")
            | Lead.phone.ilike(f"%{search}%")
            | Lead.decision_maker_phone.ilike(f"%{search}%")
        )

    if dashboard_tier:
        if dashboard_tier not in ('qualified','agency_qualified','fully_enriched','needs_review','rejected'):
            raise HTTPException(400,'Invalid dashboard tier')
        cols=(Lead.id,Lead.category,Lead.country,Lead.city,Lead.address,Lead.source,Lead.status,Lead.research_status,Lead.qualification_status,Lead.research_checks,Lead.decision_maker_name,Lead.decision_maker_title,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone,Lead.website,Lead.business_name)
        def matches(r):
            view=dashboard_classify(r)
            return bool(view.get('agency_qualified')) if dashboard_tier=='agency_qualified' else view['tier']==dashboard_tier
        ids=[r.id for r in q.with_entities(*cols).yield_per(500) if matches(r)]
        q=q.filter(Lead.id.in_(ids))
    total = q.count()
    sort_columns = {
        "created_at": Lead.created_at,
        "business_name": Lead.business_name,
        "city": Lead.city,
        "category": Lead.category,
        "lead_score": Lead.lead_score,
        "scrape_job_id": Lead.scrape_job_id,
    }
    sort_column = sort_columns.get(sort_by, Lead.created_at)
    sort_expression = sort_column.asc() if sort_dir.lower() == "asc" else sort_column.desc()
    leads = (
        q.order_by(sort_expression, Lead.id.desc())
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
        lead.enrichment_data = json.dumps(analysis, ensure_ascii=False)
        lead.enrichment_confidence = float(analysis.get("confidence", 0) or 0)
        lead.research_sources = json.dumps(list(dict.fromkeys(
            [lead.website] if lead.website else []
        )), ensure_ascii=False)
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
    raise HTTPException(status_code=410, detail="Message generation is disabled. Use Gemini enrichment instead.")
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
