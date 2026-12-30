"""Apify Maps jobs. Only retry reads, never replay a billed start."""
import datetime
import json
import os
import time
import asyncio

import httpx
from fastapi import HTTPException
from database import SessionLocal, ScrapeJob, Lead, get_setting
from scrapers.site_crawler import normalise_phone
from scrapers.providers import crawl_with_fallback
from research.pipeline import enrich_lead
from config import SCRAPE_PROXY


async def crawl_website(url):
    """Compatibility hook plus provider-aware website crawler."""
    return await crawl_with_fallback(url)


def credentials():
    default = get_setting("apify_default_connection", "")
    items = json.loads(get_setting("apify_connections", "[]"))
    item = next((v for v in items if v["id"] == default), None)
    token = (item["token"] if item else os.getenv("APIFY_API_TOKEN", "")).strip()
    if not token:
        raise HTTPException(400, "Connect Apify in Settings or set APIFY_API_TOKEN in .env.")
    return token, item


def request(token, path, method="GET", timeout=15, **kwargs):
    attempts = 3 if method == "GET" else 1
    for attempt in range(attempts):
        try:
            res = httpx.request(method, "https://api.apify.com/v2/" + path,
                                headers={"Authorization": "Bearer " + token},
                                timeout=timeout, proxy=SCRAPE_PROXY or None, **kwargs)
            if res.is_success:
                return res.json()
            if res.status_code in (401, 403, 402):
                if "limit" in res.text.lower() or res.status_code == 402:
                    raise HTTPException(403, "Apify usage limit reached. Check Billing in Apify Console.")
                raise HTTPException(403, "Check the Apify token and Actor permissions in Settings.")
            detail = f"Apify returned HTTP {res.status_code}."
            if res.status_code == 400:
                try:
                    body = res.json()
                    detail = body.get("error", {}).get("message") or detail
                except (ValueError, AttributeError):
                    pass
            if res.status_code not in (429, 500, 502, 503, 504):
                raise HTTPException(502, detail)
        except (httpx.RequestError, ValueError) as exc:
            detail = ("Apify connection refused (10061). Check the server proxy and firewall for api.apify.com:443."
                      if "10061" in str(exc) else "Cannot reach Apify or read its response. Check network and proxy settings.")
            if method == "POST":
                detail += " Check Apify Console for an existing run before retrying."
        if attempt + 1 < attempts:
            time.sleep(2 ** attempt)
    raise HTTPException(503, detail)


def launch(query, country, limit, max_charge_usd):
    token, _ = credentials()
    location = "" if not country or country == "Unknown" else ", " + country
    result = request(token, "acts/compass~crawler-google-places/runs", "POST",
                     params={"timeout":300,"maxTotalChargeUsd":max_charge_usd,"maxItems":limit,"restartOnError":False}, json={"searchStringsArray": [query + location],
                     "maxCrawledPlacesPerSearch": limit, "language": "en",
                     "scrapePlaceDetailPage": False})
    run = result.get("data", {})
    if not run.get("id"):
        raise HTTPException(502, "No Apify run ID received. Check Apify Console before retrying.")
    return token, run["id"]


def collect(job_id, token, run_id, limit, mode='qualified'):
    path = "actor-runs/" + run_id
    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        try:
            deadline = time.monotonic() + 360
            while True:
                db.expire_all()
                job = db.get(ScrapeJob, job_id)
                if not job or job.status == "cancelled":
                    request(token, path + "/abort", "POST")
                    return
                if time.monotonic() >= deadline:
                    raise HTTPException(504, "Apify polling timed out.")
                run = request(token, path, params={"waitForFinish": 5})["data"]
                if run["status"] == "SUCCEEDED":
                    break
                if run["status"] not in ("READY", "RUNNING"):
                    raise HTTPException(502, "Apify run ended with status " + run["status"])
                time.sleep(1)
            items = request(token, "datasets/" + run["defaultDatasetId"] + "/items",
                            params={"clean": "true", "limit": limit})
            db.expire_all()
            job = db.get(ScrapeJob, job_id)
            if not job or job.status == "cancelled":
                return
            if not isinstance(items, list):
                raise ValueError("Invalid dataset")
            found = db.query(Lead).filter_by(scrape_job_id=job_id).count()
            scraped = 0
            for item in items[:limit]:
                db.refresh(job)
                if job.status == 'cancelled': return
                name = (item.get("title") or "").strip()
                if not name:
                    continue
                scraped += 1
                address = item.get("address")
                existing = db.query(Lead).filter_by(business_name=name, city=job.city)
                if address:
                    existing = existing.filter((Lead.address == address) | (Lead.address == None))
                lead = existing.first()
                if lead:
                    if not lead.website and item.get('website'):
                        lead.website=item['website']
                    if lead.research_status != 'completed':
                        asyncio.run(enrich_lead(lead, db, website_crawler=crawl_website,
                                               qualified_mode=(mode == 'qualified')))
                        db.commit()
                    db.refresh(job)
                    if job.status == 'cancelled': return
                    continue
                website = item.get("website")
                lead = Lead(business_name=name, city=job.city, country=job.country,
                            category=item.get("categoryName") or job.category,
                            address=address, phone=normalise_phone(item.get("phoneUnformatted") or item.get("phone"),job.country or ''),
                            website=website, has_website=bool(website), maps_url=item.get("url"),
                            google_rating=item.get("totalScore"), review_count=item.get("reviewsCount"),
                            source="google_maps", scrape_job_id=job_id,
                            status="researching", research_status="researching")
                db.add(lead)
                db.commit()
                found += 1
                db.refresh(job)
                if job.status == 'cancelled': return
                job.leads_scraped, job.leads_found = scraped, found
                job.progress = min(95, 50 + 45*scraped/max(len(items),1))
                db.commit()
                asyncio.run(enrich_lead(lead, db, website_crawler=crawl_website,
                                       qualified_mode=(mode == 'qualified')))
                db.commit()
                db.refresh(job)
                if job.status == 'cancelled': return
            if not scraped:
                raise HTTPException(502, "Apify returned no usable listings. Check the search and usage limit.")
            batch_query = db.query(Lead).filter_by(scrape_job_id=job_id)
            found = batch_query.count()
            payload = json.loads(job.task_payload or '{}')
            payload['qualified_count'] = batch_query.filter_by(qualification_status='qualified',research_status='completed').count()
            job.task_payload = json.dumps(payload)
            job.leads_scraped, job.leads_found = scraped, payload['qualified_count'] if mode=='qualified' else found
            if mode=='qualified' and payload['qualified_count']<limit:
                job.error_message=f"Qualified {payload['qualified_count']} of {limit} requested; review incomplete candidates. No further paid run was launched."
            job.status, job.progress = "completed", 100
            job.completed_at = datetime.datetime.utcnow()
            db.commit()
        except Exception as exc:
            db.rollback()
            job = db.get(ScrapeJob, job_id)
            if job and job.status != "cancelled":
                job.status = "failed"
                job.error_message = exc.detail if isinstance(exc, HTTPException) else "Apify import error. Check run " + run_id
                job.completed_at = datetime.datetime.utcnow()
                db.commit()
