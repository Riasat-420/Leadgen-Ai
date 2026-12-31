import datetime
from sqlalchemy import (
    create_engine, Column, Integer, String, Float,
    Boolean, Text, DateTime
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from config import DATABASE_URL

if "sqlite" in DATABASE_URL:
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
    )
else:
    engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# ── Models ─────────────────────────────────────────────────

class Lead(Base):
    __tablename__ = "leads"

    id            = Column(Integer, primary_key=True, index=True)
    business_name = Column(String, nullable=False, index=True)
    category      = Column(String, index=True)
    phone         = Column(String)
    email         = Column(String)
    decision_maker_name  = Column(String)
    decision_maker_title = Column(String)
    decision_maker_email = Column(String)
    decision_maker_phone = Column(String)
    linkedin_profile     = Column(String)
    caller_name          = Column(String)
    remarks              = Column(Text)
    hiring_status        = Column(String, default="Unknown")
    hiring_details       = Column(Text)
    source_urls          = Column(Text)
    crawl_status         = Column(String)
    website_data         = Column(Text)
    website       = Column(String)
    address       = Column(String)
    city          = Column(String, index=True)
    country       = Column(String)
    source        = Column(String, default="google_maps", index=True)  # google_maps|upwork|freelancer|linkedin|fiverr
    scrape_job_id = Column(Integer, index=True)  # batch/job that created this lead
    qualification_status = Column(String, default="needs_review", index=True)
    qualification_reason = Column(Text)
    enrichment_data = Column(Text)
    enrichment_confidence = Column(Float)
    research_sources = Column(Text)
    research_status = Column(String, default="pending", index=True)  # pending|researching|completed|blocked
    research_checks = Column(Text)
    research_completed_at = Column(DateTime)

    # Google Maps data
    google_rating = Column(Float)
    review_count  = Column(Integer)
    maps_url      = Column(String)

    # Website health
    has_website          = Column(Boolean, default=False)
    website_loads        = Column(Boolean)
    has_ssl              = Column(Boolean)
    load_time_ms         = Column(Integer)
    mobile_friendly      = Column(Boolean)
    has_whatsapp         = Column(Boolean)
    has_contact_form     = Column(Boolean)
    has_google_analytics = Column(Boolean)
    seo_score            = Column(Integer)
    page_title           = Column(String)
    meta_description     = Column(String)

    # AI analysis
    ai_analysis  = Column(Text)
    lead_score   = Column(Float, default=0)
    score_reason = Column(Text)
    pitch_angle  = Column(Text)
    issues_found = Column(Text)   # JSON list
    opportunities= Column(Text)   # JSON list

    # Generated messages
    cold_email_subject = Column(String)
    cold_email_body    = Column(Text)
    whatsapp_message   = Column(Text)
    followup_1         = Column(Text)
    followup_2         = Column(Text)

    # Outreach tracking
    status          = Column(String, default="new", index=True)
    emails_sent     = Column(Integer, default=0)
    last_contacted  = Column(DateTime)
    next_followup   = Column(DateTime)
    reply_received  = Column(Boolean, default=False)
    reply_text      = Column(Text)
    notes           = Column(Text)

    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow,
                        onupdate=datetime.datetime.utcnow)


class VerificationBatch(Base):
    __tablename__ = 'verification_batches'
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class VerifiedRecord(Base):
    __tablename__ = 'verified_records'
    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, index=True, nullable=False)
    state = Column(String, default='pending', index=True)
    raw = Column(Text, nullable=False)
    identity = Column(Text, nullable=False)
    result = Column(Text, default='{}')
    duplicate_of = Column(Integer)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)


class OutreachLog(Base):
    __tablename__ = "outreach_logs"

    id               = Column(Integer, primary_key=True, index=True)
    lead_id          = Column(Integer, index=True)
    message_type     = Column(String)   # email | whatsapp | sms
    message_subject  = Column(String)
    message_body     = Column(Text)
    sent_at          = Column(DateTime, default=datetime.datetime.utcnow)
    status           = Column(String, default="sent")  # sent | failed | delivered
    follow_up_number = Column(Integer, default=0)      # 0 = initial

    # Email tracking
    tracking_id      = Column(String, unique=True, index=True)
    email_opened     = Column(Boolean, default=False)
    email_opened_at  = Column(DateTime)
    link_clicked     = Column(Boolean, default=False)
    link_clicked_at  = Column(DateTime)
    open_count       = Column(Integer, default=0)


class ScrapeJob(Base):
    __tablename__ = "scrape_jobs"

    id            = Column(Integer, primary_key=True, index=True)
    query         = Column(String)
    city          = Column(String)
    category      = Column(String)
    country       = Column(String)
    status        = Column(String, default="pending")  # pending|running|completed|failed
    leads_found   = Column(Integer, default=0)
    leads_scraped = Column(Integer, default=0)
    progress      = Column(Float, default=0)
    error_message = Column(Text)
    task_payload = Column(Text)
    started_at    = Column(DateTime)
    completed_at  = Column(DateTime)
    created_at    = Column(DateTime, default=datetime.datetime.utcnow)


# ── Helpers ────────────────────────────────────────────────

def create_tables():
    Base.metadata.create_all(bind=engine)


class CallerDelivery(Base):
    """Immutable, unique suppression keys survive job deletion."""
    __tablename__ = 'caller_deliveries'
    key = Column(String(64),primary_key=True)
    job_id = Column(Integer,index=True,nullable=False)
    reference = Column(String(24),nullable=False)
    created_at = Column(DateTime,default=datetime.datetime.utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key   = Column(String, primary_key=True, index=True)
    value = Column(Text, nullable=False)


def get_setting(key: str, default: str = "") -> str:
    db = SessionLocal()
    try:
        s = db.query(Setting).filter(Setting.key == key).first()
        return s.value if s else default
    finally:
        db.close()


def set_setting(key: str, value: str):
    db = SessionLocal()
    try:
        s = db.query(Setting).filter(Setting.key == key).first()
        if s:
            s.value = value
        else:
            s = Setting(key=key, value=value)
            db.add(s)
        db.commit()
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
