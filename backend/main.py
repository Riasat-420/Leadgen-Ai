"""
LeadGen AI — FastAPI Application Entry Point
"""
import sys
import os

# Ensure backend/ is in path so imports work
sys.path.insert(0, os.path.dirname(__file__))

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from database import create_tables
from research import evidence_ledger
from migrate import run_migrations
from outreach.email_sender import start_scheduler, stop_scheduler
from config import ENABLE_OUTREACH
from routers import callers, leads, scraper, outreach, dashboard, settings
from routers import enrichment
from routers import tracking, research, job_research, workspace_v6
from routers import verification as verification_router
import verification

app = FastAPI(
    title="LeadGen AI",
    description="AI-powered lead generation and outreach automation",
    version="1.0.0",
)

# ── CORS ───────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ────────────────────────────────────────────────
app.include_router(callers.router)
app.include_router(enrichment.router)
app.include_router(leads.router)
app.include_router(scraper.router)
app.include_router(outreach.router)
app.include_router(dashboard.router)
app.include_router(tracking.router)
app.include_router(settings.router)
app.include_router(research.router)
app.include_router(workspace_v6.router)
app.include_router(job_research.router)
app.include_router(verification_router.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "LeadGen AI", "runtime_version": "incremental-discovery-v8.1-2026-12-31"}

# ── Static Frontend ────────────────────────────────────────
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.exists(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

# ── Lifecycle ──────────────────────────────────────────────
@app.on_event("startup")
def on_startup():
    run_migrations()
    create_tables()
    verification.recover()
    scraper.recover_jobs()
    if ENABLE_OUTREACH:
        start_scheduler()
    print("[LeadGen AI] Server running at http://localhost:8005")
    print("[LeadGen AI] Dashboard: http://localhost:8005")
    print("[LeadGen AI] API Docs:  http://localhost:8005/docs")


@app.on_event("shutdown")
def on_shutdown():
    if ENABLE_OUTREACH:
        stop_scheduler()


# ── Health check ───────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    from config import HOST, PORT
    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
