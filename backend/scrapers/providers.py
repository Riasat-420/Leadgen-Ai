"""Provider registry for public research and website enrichment.

Providers return a common shape so Apify, Firecrawl, and local open-source
scrapers can be swapped without changing the lead database or Gemini prompts.
"""
import httpx
from config import FIRECRAWL_API_KEY, FIRECRAWL_BASE_URL, FIRECRAWL_LOCAL
from scrapers.site_crawler import crawl_website


def provider_status() -> list[dict]:
    from scrapers.jobspy_adapter import available as jobspy_available
    return [
        {"id": "apify", "enabled": bool(__import__('os').getenv("APIFY_API_TOKEN", "")),
         "kind": "cloud", "capabilities": ["maps", "search", "actors"]},
        {"id": "firecrawl", "enabled": bool(FIRECRAWL_API_KEY) or FIRECRAWL_LOCAL,
         "kind": "cloud", "capabilities": ["search", "website_extract"]},
        {"id": "local", "enabled": True, "kind": "open_source",
         "capabilities": ["maps", "website_extract", "html", "structured_data"]},
        {"id": "jobspy", "enabled": jobspy_available(), "kind": "open_source",
         "capabilities": ["linkedin_jobs", "indeed_jobs", "glassdoor_jobs", "public_job_boards"]},
    ]


async def firecrawl_scrape(url: str) -> dict:
    if not FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL:
        raise RuntimeError("FIRECRAWL_API_KEY is not configured")
    headers = {"Content-Type": "application/json"}
    if FIRECRAWL_API_KEY:
        headers["Authorization"] = f"Bearer {FIRECRAWL_API_KEY}"
    payload = {"url": url, "formats": ["markdown", "html"], "onlyMainContent": True}
    async with httpx.AsyncClient(timeout=45) as client:
        route = "/v2/scrape" if FIRECRAWL_LOCAL else "/v1/scrape"
        response = await client.post(f"{FIRECRAWL_BASE_URL}{route}", headers=headers, json=payload)
        response.raise_for_status()
        data = response.json().get("data", response.json())
    return {"provider": "firecrawl", "status": "completed", "url": url,
            "markdown": data.get("markdown", ""), "html": data.get("html", ""),
            "metadata": data.get("metadata", {})}


async def firecrawl_search(query: str, limit: int = 10) -> list[dict]:
    if FIRECRAWL_LOCAL:
        raise RuntimeError("Firecrawl Local does not provide its own search index; use Apify fallback")
    if not FIRECRAWL_API_KEY and not FIRECRAWL_LOCAL:
        raise RuntimeError("FIRECRAWL_API_KEY is not configured")
    headers = {"Content-Type": "application/json"}
    if FIRECRAWL_API_KEY:
        headers["Authorization"] = f"Bearer {FIRECRAWL_API_KEY}"
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.post(f"{FIRECRAWL_BASE_URL}/v1/search", headers=headers,
                                     json={"query": query, "limit": min(limit, 100)})
        response.raise_for_status()
        data = response.json()
    return data.get("data", data.get("results", [])) or []


async def crawl_with_fallback(url: str) -> dict:
    """Prefer Firecrawl when configured, otherwise use the local safe crawler."""
    errors = []
    if FIRECRAWL_API_KEY:
        try:
            return await firecrawl_scrape(url)
        except Exception as exc:
            errors.append({"provider": "firecrawl", "error": type(exc).__name__})
    local = await crawl_website(url)
    local["provider"] = "local"
    local["fallback_errors"] = errors
    return local
