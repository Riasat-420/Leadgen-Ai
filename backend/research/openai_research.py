"""Evidence-first UK business research using the OpenAI Responses API."""
import json
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from database import get_setting


def credentials() -> tuple[str, str]:
    key = (get_setting("openai_api_key", "") or os.getenv("OPENAI_API_KEY", "")).strip()
    model = (get_setting("openai_model", "") or os.getenv("OPENAI_MODEL", "o4-mini-deep-research")).strip()
    return key, model


def _lead_context(lead: Any) -> str:
    fields = {
        "Business": getattr(lead, "business_name", ""),
        "Website": getattr(lead, "website", ""),
        "Category": getattr(lead, "category", ""),
        "Location": ", ".join(filter(None, [getattr(lead, "city", ""), getattr(lead, "country", "United Kingdom")])),
        "Known business email": getattr(lead, "email", ""),
        "Known business phone": getattr(lead, "phone", ""),
        "Existing decision maker": " ".join(filter(None, [getattr(lead, "decision_maker_name", ""), getattr(lead, "decision_maker_title", "")])),
        "Existing public sources": getattr(lead, "source_urls", ""),
    }
    return "\n".join(f"{key}: {value}" for key, value in fields.items() if value)


async def deep_research_lead(lead: Any) -> dict:
    """Search public web sources and return structured, cited business findings."""
    api_key, model = credentials()
    if not api_key:
        raise RuntimeError("OpenAI API key is not configured")

    prompt = f"""Research this UK B2B business using public web sources and the web search tool.

{_lead_context(lead)}

Find and cross-check:
- What the business does, its business model, services, geography, and useful cold-call context.
- A real decision maker (owner, director, founder, partner, managing director, or equivalent), exact role, and only contact details publicly tied to that person. Distinguish a shared office number from a direct line.
- Current hiring signals. Only say Hiring when a current open role is supported by a dated/current source. If no current role can be verified, use Unknown, not Not Hiring.
- A concise, specific pitch angle useful to a cold caller.

Use official company pages, Companies House, professional profiles, reputable directories, and current job pages. Do not infer or invent people, titles, emails, phone numbers, hiring, or facts. If a detail cannot be verified, return null or Unknown. Every decision-maker detail and hiring claim must cite one or more URLs from the actual web search citations. Prefer UK sources. Keep the answer concise and return only valid JSON with exactly these keys:
{{"business_summary":"string","business_model":"string","services":["string"],"decision_maker_name":null,"decision_maker_title":null,"decision_maker_email":null,"decision_maker_phone":null,"linkedin_profile":null,"decision_maker_source_urls":[],"hiring_status":"Unknown","hiring_evidence":null,"hiring_source_urls":[],"pitch_notes":"string"}}"""

    payload = {
        "model": model,
        "tools": [{"type": "web_search_preview"}],
        "input": prompt,
        "max_output_tokens": 2200,
    }
    timeout = httpx.Timeout(240.0, connect=20.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    if response.is_error:
        try:
            detail = response.json().get("error", {}).get("message", "")
        except Exception:
            detail = ""
        raise RuntimeError(f"OpenAI research failed ({response.status_code}): {detail or response.text[:500]}")

    data = response.json()
    text_parts: list[str] = []
    citations: list[str] = []
    for item in data.get("output", []):
        if item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if part.get("type") == "output_text" and part.get("text"):
                text_parts.append(part["text"])
                for annotation in part.get("annotations", []):
                    url = annotation.get("url") if isinstance(annotation, dict) else None
                    if url and urlparse(url).scheme in {"http", "https"}:
                        citations.append(url)
    raw_text = "\n".join(text_parts).strip()
    if not raw_text:
        raise RuntimeError("OpenAI returned no research text")
    try:
        findings = json.loads(raw_text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw_text, re.S)
        if not match:
            raise RuntimeError("OpenAI returned research that did not match the expected JSON format")
        findings = json.loads(match.group(0))
    if not isinstance(findings, dict):
        raise RuntimeError("OpenAI returned an invalid research object")

    citations = list(dict.fromkeys(citations))
    cited_set = set(citations)
    dm_sources = [url for url in findings.get("decision_maker_source_urls", []) if url in cited_set]
    hiring_sources = [url for url in findings.get("hiring_source_urls", []) if url in cited_set]
    linkedin = findings.get("linkedin_profile")
    if linkedin not in cited_set or "linkedin.com/" not in str(linkedin).lower():
        linkedin = None
    findings["decision_maker_source_urls"] = dm_sources
    findings["hiring_source_urls"] = hiring_sources
    findings["linkedin_profile"] = linkedin
    findings["hiring_status"] = findings.get("hiring_status") if findings.get("hiring_status") in {"Hiring", "Not Hiring", "Unknown"} else "Unknown"
    return {"model": model, "findings": findings, "citations": citations,
            "response_id": data.get("id"), "status": "completed"}


def apply_research(lead: Any, result: dict, checks: dict, source_urls: list[str]) -> None:
    """Apply only person and hiring claims that cite returned web-search sources."""
    findings = result.get("findings", {})
    citations = result.get("citations", [])
    dm_sources = findings.get("decision_maker_source_urls", [])
    name = findings.get("decision_maker_name")
    title = findings.get("decision_maker_title")
    dm_verified = bool(name and title and dm_sources)
    if dm_verified:
        lead.decision_maker_name = str(name).strip()
        lead.decision_maker_title = str(title).strip()
        if findings.get("decision_maker_email"):
            lead.decision_maker_email = str(findings["decision_maker_email"]).strip()
        if findings.get("decision_maker_phone"):
            lead.decision_maker_phone = str(findings["decision_maker_phone"]).strip()
        if findings.get("linkedin_profile"):
            lead.linkedin_profile = findings["linkedin_profile"]
        source_urls.extend(dm_sources)
        checks["decision_maker"] = {
            **checks.get("decision_maker", {}), "status": "identified_by_openai_research",
            "provider": "openai_web_search", "name": lead.decision_maker_name,
            "title": lead.decision_maker_title, "source_urls": dm_sources,
            "email": lead.decision_maker_email, "phone": lead.decision_maker_phone,
        }

    hiring_sources = findings.get("hiring_source_urls", [])
    if findings.get("hiring_status") == "Hiring" and hiring_sources:
        lead.hiring_status = "Hiring"
        lead.hiring_details = json.dumps({"provider": "openai_web_search",
            "evidence": findings.get("hiring_evidence"), "source_urls": hiring_sources}, ensure_ascii=False)
        source_urls.extend(hiring_sources)

    source_urls.extend(citations)
    business_notes = " ".join(filter(None, [findings.get("business_summary"), findings.get("business_model"),
                                             "; ".join(findings.get("services", [])) if isinstance(findings.get("services"), list) else "",
                                             findings.get("pitch_notes")]))
    if business_notes:
        text = "OpenAI web research: " + business_notes
        existing = (lead.notes or "").strip()
        if text not in existing:
            lead.notes = (existing + "\n\n" + text).strip()[:5000]
    try:
        enrichment = json.loads(lead.enrichment_data) if lead.enrichment_data else {}
        if not isinstance(enrichment, dict):
            enrichment = {"previous_enrichment": enrichment}
    except Exception:
        enrichment = {}
    enrichment["openai_research"] = findings
    lead.enrichment_data = json.dumps(enrichment, ensure_ascii=False)
    if findings.get("pitch_notes"):
        lead.pitch_angle = str(findings["pitch_notes"]).strip()[:1200]
    checks["openai_research"] = {
        "status": "completed", "provider": "openai_web_search", "model": result.get("model"),
        "sources": citations, "decision_maker_verified": dm_verified,
        "decision_maker_source_urls": dm_sources,
        "hiring_status": lead.hiring_status or "Unknown",
        "hiring_source_urls": hiring_sources,
        "business_summary": findings.get("business_summary", ""),
        "business_model": findings.get("business_model", ""),
        "services": findings.get("services", []), "pitch_notes": findings.get("pitch_notes", ""),
    }
