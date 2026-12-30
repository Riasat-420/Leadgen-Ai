"""Public job/hiring signal discovery.

This endpoint searches public results only. It does not log into or bypass
LinkedIn, Indeed, Glassdoor, or other protected platforms.
"""
import asyncio
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from scrapers.providers import public_search
from scrapers.jobspy_adapter import available as jobspy_available, scrape as scrape_jobspy, SUPPORTED_SITES

router = APIRouter(prefix="/api/research/jobs", tags=["research"])


@router.get("/search")
async def search_job_signals(
    query: str = Query(..., min_length=2, max_length=300),
    location: str = Query("United Kingdom", max_length=120),
    limit: int = Query(10, ge=1, le=50),
    sites: str = Query("linkedin,indeed,glassdoor", max_length=300),
):
    search = f"{query} {location} jobs careers hiring"
    selected_sites = [site.strip().casefold() for site in sites.split(",") if site.strip()]
    if jobspy_available():
        try:
            results = await asyncio.to_thread(scrape_jobspy, query, location, selected_sites, limit)
            return {"provider": "jobspy", "sites": selected_sites, "query": search, "results": results}
        except Exception:
            pass
    try:
        result = await public_search(search, limit)
        return {"provider": result.get("provider"), "query": search,
                "results": result.get("results", []), "errors": result.get("errors", [])}
    except Exception as exc:
        raise HTTPException(503, f"No free public job-search source is available: {type(exc).__name__}")
