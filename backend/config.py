import os
from dotenv import load_dotenv

from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / '.env')

# The managed Windows environment may expose a dead localhost proxy
# (127.0.0.1:9). It causes Google/Apify requests to fail before reaching the
# internet. Real proxies remain supported by setting LEADGEN_BYPASS_PROXY=false.
if os.getenv("LEADGEN_BYPASS_PROXY", "true").lower() in {"1", "true", "yes"}:
    for _proxy_name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        if os.getenv(_proxy_name, "").strip().lower().rstrip("/") in {
            "http://127.0.0.1:9", "http://localhost:9"
        }:
            os.environ.pop(_proxy_name, None)

# ── Gemini AI ──────────────────────────────────────────────
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_FALLBACK_MODELS: list[str] = [
    value.strip() for value in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.8-flash,gemini-3.0-flash,gemini-2.5-flash,gemini-1.5-flash",
    ).split(",") if value.strip()
]
ENABLE_OUTREACH: bool = os.getenv("ENABLE_OUTREACH", "false").lower() in {"1", "true", "yes"}
FIRECRAWL_API_KEY: str = os.getenv("FIRECRAWL_API_KEY", "").strip()
FIRECRAWL_BASE_URL: str = os.getenv("FIRECRAWL_BASE_URL", "https://api.firecrawl.dev").rstrip("/")
FIRECRAWL_LOCAL: bool = os.getenv("FIRECRAWL_LOCAL", "false").lower() in {"1", "true", "yes"}
LEADGEN_BYPASS_PROXY: bool = os.getenv("LEADGEN_BYPASS_PROXY", "true").lower() in {"1", "true", "yes"}
RESEARCH_GATE_ENABLED: bool = os.getenv("RESEARCH_GATE_ENABLED", "true").lower() in {"1", "true", "yes"}
RESEARCH_GATE_REQUIRE_GEMINI: bool = os.getenv("RESEARCH_GATE_REQUIRE_GEMINI", "false").lower() in {"1", "true", "yes"}
RESEARCH_GATE_REQUIRE_WEBSITE: bool = os.getenv("RESEARCH_GATE_REQUIRE_WEBSITE", "false").lower() in {"1", "true", "yes"}

# ── Gmail ──────────────────────────────────────────────────
GMAIL_USER: str = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD: str = os.getenv("GMAIL_APP_PASSWORD", "")
SENDER_NAME: str = os.getenv("SENDER_NAME", "Your Agency")

# ── Twilio SMS (optional) ──────────────────────────────────
TWILIO_ACCOUNT_SID: str = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN: str = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER: str = os.getenv("TWILIO_FROM_NUMBER", "")

# ── Database ───────────────────────────────────────────────
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./leadgen.db")
if DATABASE_URL.startswith('sqlite:///') and not DATABASE_URL.endswith(':memory:'):
    db_path = Path(DATABASE_URL[len('sqlite:///'):])
    if not db_path.is_absolute():
        DATABASE_URL = 'sqlite:///' + (PROJECT_ROOT / 'backend' / db_path).resolve().as_posix()

# ── Outreach limits ────────────────────────────────────────
MAX_EMAILS_PER_DAY: int = int(os.getenv("MAX_EMAILS_PER_DAY", "50"))
FOLLOWUP_DAY_1: int = int(os.getenv("FOLLOWUP_DAY_1", "3"))
FOLLOWUP_DAY_2: int = int(os.getenv("FOLLOWUP_DAY_2", "7"))

# ── Scraping ───────────────────────────────────────────────
SCRAPE_DELAY_MIN: float = 2.0
SCRAPE_DELAY_MAX: float = 5.0
SCRAPE_PROXY: str = os.getenv("SCRAPE_PROXY", "").strip()
DEFAULT_MAX_RESULTS: int = 30

# ── Server ─────────────────────────────────────────────────
HOST: str = os.getenv("HOST", "0.0.0.0")
PORT: int = int(os.getenv("PORT", "8005"))

# ── Email Tracking ─────────────────────────────────────────
# Set this to your public URL when deployed (e.g. https://yourapp.render.com)
TRACKING_BASE_URL: str = os.getenv("TRACKING_BASE_URL", "http://localhost:8005")

# ── Pre-configured target markets ─────────────────────────
DEFAULT_TARGETS = [
    {"platform": "google_maps", "category": "independent dental clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent dental clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent physiotherapy clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent physiotherapy clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent podiatry clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent podiatry clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent optician", "city": "Birmingham", "country": "United Kingdom", "label": "Independent opticians — Birmingham"},
    {"platform": "google_maps", "category": "independent dental clinic", "city": "London", "country": "United Kingdom", "label": "Independent dental clinics — London"},
    {"platform": "google_maps", "category": "independent physiotherapy clinic", "city": "Manchester", "country": "United Kingdom", "label": "Independent physiotherapy clinics — Manchester"},
    {"platform": "google_maps", "category": "independent podiatry clinic", "city": "Glasgow", "country": "United Kingdom", "label": "Independent podiatry clinics — Glasgow"},
    {"platform": "google_maps", "category": "independent optician", "city": "Cardiff", "country": "United Kingdom", "label": "Independent opticians — Cardiff"},
]
