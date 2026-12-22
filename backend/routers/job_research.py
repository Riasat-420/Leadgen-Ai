"""Public job/hiring signal discovery.

This endpoint searches public results only. It does not log into or bypass
LinkedIn, Indeed, Glassdoor, or other protected platforms.
"""
import asyncio
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from scrapers import apify_maps
from scrapers.providers import firecrawl_search
from scrapers.jobspy_adapter import available as jobspy_available, scrape as scrape_jobspy, SUPPORTED_SITES
from config import FIRECRAWL_API_KEY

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
    if FIRECRAWL_API_KEY:
        try:
            results = await firecrawl_search(search, limit)
            return {"provider": "firecrawl", "query": search, "results": results}
        except Exception:
            pass
    try:
        token, _ = apify_maps.credentials()
        response = apify_maps.request(
            token, "acts/apify~google-search-scraper/run-sync-get-dataset-items", "POST",
            params={"timeout": 60}, timeout=75,
            json={"queries": search, "maxPagesPerQuery": 1, "countryCode": "gb", "languageCode": "en"},
        )
        results = []
        for page in response if isinstance(response, list) else []:
            for item in page.get("organicResults", [])[:limit]:
                results.append({"title": item.get("title"), "url": item.get("url"),
                                "snippet": item.get("description")})
        return {"provider": "apify", "query": search, "results": results[:limit]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, f"No job-search provider is available: {type(exc).__name__}")
