"""Mandatory public-research pass for newly discovered leads.

The pipeline deliberately uses public evidence only. It never logs into
LinkedIn, Indeed, Glassdoor, or social platforms and never fabricates a
decision-maker when a public source does not identify one.
"""
import asyncio
import datetime
import json
import math
import os
import re
from typing import Any

from ai.analyzer import analyze_lead
from config import RESEARCH_GATE_ENABLED, RESEARCH_GATE_REQUIRE_GEMINI, RESEARCH_GATE_REQUIRE_WEBSITE
from database import Lead, ScrapeJob, SessionLocal, get_setting
from scrapers.jobspy_adapter import available as jobspy_available, scrape as scrape_jobspy
from scrapers.providers import crawl_with_fallback, public_search
from scrapers.estate_agents import is_agency, search_agents, match_manager
from scrapers.site_crawler import apply_crawl
from research.openai_research import apply_research as apply_openai_research, credentials as openai_credentials, deep_research_lead


def _json_safe(value: Any):
    """Convert pandas/numpy values and other provider values to JSON-safe data."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    return str(value)


def _append_sources(lead: Lead, urls: list[str]):
    current = [line.strip() for line in (lead.source_urls or '').splitlines() if line.strip()]
    lead.source_urls = '\n'.join(dict.fromkeys(current + [url for url in urls if url])) or None
    lead.research_sources = json.dumps(list(dict.fromkeys(current + [url for url in urls if url])), ensure_ascii=False)


def _pitch_notes(lead: Lead, checks: dict, analysis: dict | None = None) -> str:
    """Keep only sourced business and outreach context in the Notes export field."""
    sections = []
    analysis = analysis or {}
    model = analysis.get('business_model')
    if isinstance(model, str) and model.strip().lower() not in {'', 'unknown', 'n/a'}:
        sections.append(f"Business model: {model.strip()}")
    platform = analysis.get('ecommerce_platform')
    if isinstance(platform, str) and platform.strip().lower() not in {'', 'unknown', 'n/a'}:
        sections.append(f"Ecommerce: {platform.strip()}")
    for label, values in (
        ('Products/services', analysis.get('product_types')),
        ('Growth signals', analysis.get('growth_signals')),
        ('Potential pitch angles', analysis.get('opportunities')),
    ):
        if isinstance(values, list):
            cleaned = [str(value).strip() for value in values if str(value).strip()]
            if cleaned:
                sections.append(f"{label}: " + '; '.join(cleaned[:4]))
    pitch = analysis.get('pitch_angle')
    if isinstance(pitch, str) and pitch.strip() and 'general digital improvement' not in pitch.lower():
        sections.append(f"Pitch angle: {pitch.strip()}")
    if lead.decision_maker_name:
        role = f" ({lead.decision_maker_title})" if lead.decision_maker_title else ''
        sections.append(f"Publicly identified contact: {lead.decision_maker_name}{role}")
    hiring = checks.get('hiring_signals', {})
    hiring_results = hiring.get('results', []) if isinstance(hiring, dict) else []
    if hiring_results:
        evidence = []
        for item in hiring_results[:3]:
            if isinstance(item, dict):
                title = item.get('title') or item.get('job_title') or item.get('position')
                company = item.get('company') or item.get('company_name')
                if title:
                    evidence.append(f"{title}" + (f" at {company}" if company else ''))
        if evidence:
            sections.append('Hiring evidence: ' + '; '.join(evidence))
    website = checks.get('website', {})
    if isinstance(website, dict):
        description = website.get('description')
        if isinstance(description, str) and description.strip():
            sections.insert(0, f"Business description: {description.strip()[:400]}")
    generated = '\n'.join(dict.fromkeys(sections)).strip()
    # Preserve notes entered by the user; research only fills an empty field.
    if not (lead.notes or '').strip():
        lead.notes = generated or None
    return lead.notes or ''


def _matching_hiring_results(results: list, business_name: str) -> list[dict]:
    """Keep only job results that identify this business as the employer."""
    tokens = re.findall(r'[a-z0-9]+', (business_name or '').lower())
    tokens = [token for token in tokens if token not in {'ltd', 'limited', 'llc', 'plc', 'the'}]
    if not tokens:
        return []
    matched = []
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        company = ' '.join(str(item.get(key) or '') for key in ('company', 'company_name', 'employer'))
        title = str(item.get('title') or item.get('job_title') or item.get('position') or '')
        haystack = re.findall(r'[a-z0-9]+', (company + ' ' + title).lower())
        common = sum(token in haystack for token in tokens)
        if common >= min(2, len(tokens)):
            matched.append(item)
    return matched


def _lead_dict(lead: Lead) -> dict:
    return {column.name: getattr(lead, column.name) for column in Lead.__table__.columns}


def _auto_qualify(lead: Lead, checks: dict, qualified_mode: bool) -> dict:
    """Turn the completed evidence pass into a conservative qualification decision."""
    website = checks.get('website', {})
    decision = checks.get('decision_maker', {})
    social = checks.get('social_profiles', {})
    hiring = checks.get('hiring_signals', {})
    gemini = checks.get('gemini', {})
    openai = checks.get('openai_research', {})
    points = []
    score = 0
    if website.get('status') in {'completed', 'partial'} and website.get('pages', 0) > 0:
        score += 30; points.append('public website crawled')
    if decision.get('name') and decision.get('title') and decision.get('source_urls'):
        score += 25; points.append('decision-maker identified from public evidence')
    elif decision.get('status') == 'evidence_found':
        score += 15; points.append('decision-maker evidence found')
    if social.get('status') == 'found':
        score += 15; points.append('public social/profile links found')
    if hiring.get('status') == 'found':
        score += 15; points.append('public hiring signal found')
    if gemini.get('status') == 'completed':
        score += 15; points.append('Gemini enrichment completed')
    openai_sources = openai.get('sources', [])
    if openai.get('status') == 'completed' and len(openai_sources) >= 2:
        score += 20; points.append('OpenAI web research returned multiple cited sources')

    researched_company = (
        website.get('status') in {'completed', 'partial'} and website.get('pages', 0) > 0
    ) or (openai.get('status') == 'completed' and len(openai_sources) >= 2)

    # Qualified mode requires a named decision-maker, a role, and a source URL.
    # Missing details stay in needs_review; the crawler never invents a person.
    qualified = bool(
        checks.get('pipeline', {}).get('status') != 'failed'
        and researched_company
        and decision.get('name')
        and decision.get('title')
        and decision.get('source_urls')
        and score >= 45
    )
    lead.qualification_status = 'qualified' if qualified else 'needs_review'
    lead.qualification_reason = f"Automatic research score {score}/100: " + (
        '; '.join(points) if points else 'insufficient public evidence'
    )
    return {'status': lead.qualification_status, 'score': score, 'reasons': points,
            'mode': 'qualified' if qualified_mode else 'research'}


async def _job_signals(lead: Lead, searcher=None) -> tuple[str, dict]:
    """Use JobSpy first, then public search results as a no-key fallback."""
    query = f'"{lead.business_name}"'
    location = ', '.join(value for value in (lead.city, lead.country) if value) or 'United Kingdom'
    sites = ['linkedin', 'indeed', 'glassdoor']
    errors = []
    results = []
    provider = None
    if jobspy_available():
        try:
            results = await asyncio.wait_for(
                asyncio.to_thread(scrape_jobspy, query, location, sites, 5), timeout=12
            )
            provider = 'jobspy'
        except Exception as exc:
            errors.append({'provider': 'jobspy', 'error': type(exc).__name__})
    results = _matching_hiring_results(results, lead.business_name)
    if not results:
        try:
            search = await asyncio.wait_for(
                (searcher or public_search)(f'"{lead.business_name}" jobs careers vacancies {location}', 5), timeout=25
            )
            results = _matching_hiring_results(search.get('results', []), lead.business_name)
            provider = search.get('provider') or provider
            errors.extend(search.get('errors', []))
        except Exception as exc:
            errors.append({'provider': 'public_search', 'error': type(exc).__name__})
    results = _json_safe(results)
    return provider or 'none', {
        'status': 'found' if results else 'no_results',
        'query': f'{query} careers hiring jobs {location}',
        'results': results,
        'errors': errors,
    }


async def enrich_lead(lead: Lead, db, website_crawler=None, public_searcher=None,
                      qualified_mode: bool = False) -> dict:
    """Run every configured public research check before a lead is surfaced."""
    if not RESEARCH_GATE_ENABLED:
        lead.research_status = 'completed'
        lead.status = 'new'
        db.commit()
        return {'status': 'completed', 'gate': 'disabled'}

    lead.research_status = 'researching'
    lead.status = 'researching'
    db.commit()
    checks: dict[str, Any] = {}
    source_urls: list[str] = []

    try:
        # 1. Website and public contact/social extraction.
        if lead.website:
            crawler = website_crawler or crawl_with_fallback
            website_result = await crawler(lead.website)
            apply_crawl(lead, website_result)
            source_urls.extend(page.get('url') for page in website_result.get('pages', []))
            checks['website'] = {
                'status': website_result.get('status', 'failed'),
                'provider': website_result.get('provider', 'local'),
                'pages': len(website_result.get('pages', [])),
                'emails': len(website_result.get('emails', [])),
                'people': len(website_result.get('people', [])),
                'description': next((page.get('description') for page in website_result.get('pages', [])
                                     if page.get('description')), ''),
                'social_profiles': website_result.get('socials', []),
                'errors': website_result.get('errors', []),
            }
            social_urls = website_result.get('socials', [])
        else:
            lead.crawl_status = 'no_website'
            social_urls = []
            checks['website'] = {'status': 'no_website', 'provider': 'none', 'pages': 0}

        # 2. Public decision-maker and social-profile search.
        decision_query = (f'"{lead.business_name}" founder owner director CEO '
                          f'site:linkedin.com/in OR site:linkedin.com/company OR site:facebook.com OR site:instagram.com')
        searcher = public_searcher or public_search
        try:
            agency = is_agency(lead)
            if agency:
                decision_search = await search_agents(searcher, lead.city, lead.country, lead.business_name)
            else:
                decision_search = await asyncio.wait_for(searcher(decision_query, 8), timeout=25)
        except Exception as exc:
            decision_search = {'provider': None, 'results': [], 'errors': [{'error': type(exc).__name__}]}
        decision_results = _json_safe(decision_search.get('results', []))
        decision_urls = [item.get('url') for item in decision_results if isinstance(item, dict)]
        source_urls.extend(decision_urls)
        social_urls.extend(url for url in decision_urls if any(domain in (url or '').lower()
                                                               for domain in ('linkedin.com', 'instagram.com', 'facebook.com', 'x.com', 'twitter.com')))
        linkedin_urls = [url for url in social_urls if isinstance(url, str) and 'linkedin.com/' in url.lower() and '/in/' in url.lower()]
        manager_source = match_manager(lead, decision_results) if agency else None
        if not agency and linkedin_urls and not lead.linkedin_profile:
            lead.linkedin_profile = linkedin_urls[0]
        if not agency and not lead.decision_maker_name:
            for item in decision_results:
                if not isinstance(item, dict) or 'linkedin.com/in/' not in (item.get('url') or '').lower():
                    continue
                title = (item.get('title') or '').replace(' | LinkedIn', '').replace(' - LinkedIn', '')
                parts = [part.strip() for part in re.split(r'\s[-–|]\s', title) if part.strip()]
                role_index = next((index for index, part in enumerate(parts)
                                   if re.search(r'\b(owner|founder|director|chief|ceo|president|partner|managing director)\b', part, re.I)), None)
                if role_index is not None and role_index > 0 and len(parts[0].split()) >= 2:
                    lead.decision_maker_name = parts[0][:120]
                    lead.decision_maker_title = parts[role_index][:120]
                    lead.linkedin_profile = item.get('url')
                    break
        checks['decision_maker'] = {
            'status': 'identified_in_search' if manager_source else ('identified_on_website' if lead.decision_maker_name else ('evidence_found' if decision_results else 'no_results')),
            'provider': decision_search.get('provider'),
            'name': lead.decision_maker_name,
            'title': lead.decision_maker_title,
            'source_urls': list(dict.fromkeys(
                ([manager_source] if manager_source else [])
                + ([lead.linkedin_profile] if not agency and lead.linkedin_profile and lead.decision_maker_name else [])
                + [person.get('source') for person in website_result.get('people', [])
                   if person.get('name') == lead.decision_maker_name and person.get('source')]
                + [item.get('url') for item in decision_results
                   if not agency and isinstance(item, dict) and lead.decision_maker_name
                   and lead.decision_maker_name.lower() in (item.get('title') or '').lower()]
            )),
            'evidence': decision_results,
            'errors': decision_search.get('errors', []),
        }
        checks['social_profiles'] = {
            'status': 'found' if social_urls else 'no_results',
            'urls': list(dict.fromkeys(social_urls)),
            'provider': decision_search.get('provider'),
            'evidence': [item for item in decision_results if isinstance(item, dict) and any(
                site in (item.get('url') or '').lower()
                for site in ('linkedin.com', 'facebook.com', 'instagram.com', 'x.com', 'twitter.com')
            )],
        }

        # 3. Hiring signals from JobSpy and public search fallbacks.
        hiring_provider, hiring = await _job_signals(lead, searcher)
        lead.hiring_status = 'Hiring' if hiring.get('results') else 'Unknown'
        lead.hiring_details = json.dumps({'provider': hiring_provider, **hiring}, ensure_ascii=False)
        source_urls.extend(item.get('url') for item in hiring.get('results', []) if isinstance(item, dict))
        checks['hiring_signals'] = {'provider': hiring_provider, **hiring}

        # 4. Gemini structured enrichment, when configured.
        gemini_key = get_setting('gemini_api_key', '').strip() or os.getenv('GEMINI_API_KEY', '').strip()
        if gemini_key:
            analysis = await asyncio.to_thread(analyze_lead, _lead_dict(lead))
            lead.enrichment_data = json.dumps(_json_safe(analysis), ensure_ascii=False)
            lead.enrichment_confidence = float(analysis.get('confidence', 0) or 0)
            lead.issues_found = json.dumps(analysis.get('issues_found', []), ensure_ascii=False)
            lead.opportunities = json.dumps(analysis.get('opportunities', []), ensure_ascii=False)
            lead.pitch_angle = analysis.get('pitch_angle', '')
            lead.ai_analysis = json.dumps(_json_safe(analysis), ensure_ascii=False)
            checks['gemini'] = {'status': 'completed' if analysis.get('analysis_status') != 'failed' else 'failed',
                                'confidence': lead.enrichment_confidence,
                                'model': analysis.get('model'),
                                'error': analysis.get('analysis_error')}
        else:
            checks['gemini'] = {'status': 'not_configured'}

        # 5. Source-cited OpenAI Deep Research, when the user configures a key.
        openai_key, openai_model = openai_credentials()
        if openai_key:
            try:
                openai_result = await deep_research_lead(lead)
                apply_openai_research(lead, openai_result, checks, source_urls)
            except Exception as exc:
                checks['openai_research'] = {
                    'status': 'failed', 'model': openai_model,
                    'error': f'{type(exc).__name__}: {str(exc)[:500]}',
                }
        else:
            checks['openai_research'] = {'status': 'not_configured'}

        _pitch_notes(lead, checks, analysis if gemini_key and checks['gemini'].get('status') == 'completed' else None)

        _append_sources(lead, source_urls)
        checks['qualification'] = _auto_qualify(lead, checks, qualified_mode)
        lead.research_checks = json.dumps(_json_safe(checks), ensure_ascii=False)
        required_failed = (
            (RESEARCH_GATE_REQUIRE_WEBSITE and checks['website'].get('status') in {'failed', 'no_website'})
            or (RESEARCH_GATE_REQUIRE_GEMINI and checks['gemini'].get('status') != 'completed')
        )
        lead.research_status = 'blocked' if required_failed else 'completed'
        lead.status = 'new' if lead.research_status == 'completed' else 'researching'
        lead.research_completed_at = datetime.datetime.utcnow()
        db.commit()
        return {'status': lead.research_status, 'checks': checks}
    except Exception as exc:
        checks['pipeline'] = {'status': 'failed', 'error': type(exc).__name__}
        lead.research_checks = json.dumps(_json_safe(checks), ensure_ascii=False)
        lead.research_status = 'blocked'
        lead.status = 'researching'
        lead.research_completed_at = datetime.datetime.utcnow()
        db.commit()
        return {'status': 'blocked', 'checks': checks}


def process_job_leads(job_id: int, qualified_mode: bool = False, force: bool = False):
    """Research a job's leads with bounded concurrency and independent sessions."""
    with SessionLocal() as db:
        leads = db.query(Lead.id, Lead.research_status).filter(Lead.scrape_job_id == job_id).all()
        lead_ids = [lead_id for lead_id, status in leads if force or status != 'completed']

    async def process_all():
        semaphore = asyncio.Semaphore(3)

        async def process_one(lead_id):
            async with semaphore:
                with SessionLocal() as db:
                    lead = db.get(Lead, lead_id)
                    if lead:
                        await enrich_lead(lead, db, qualified_mode=qualified_mode)

        await asyncio.gather(*(process_one(lead_id) for lead_id in lead_ids))

    if lead_ids:
        asyncio.run(process_all())
    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        if job:
            query = db.query(Lead).filter(Lead.scrape_job_id == job_id,
                                          Lead.research_status == 'completed')
            if qualified_mode:
                query = query.filter(Lead.qualification_status == 'qualified')
            job.leads_found = query.count()
            job.leads_scraped = db.query(Lead).filter(Lead.scrape_job_id == job_id).count()
            db.commit()


def process_pending_leads(limit: int = 100):
    """Backfill older raw leads after upgrading to the gated pipeline."""
    with SessionLocal() as db:
        leads = (db.query(Lead)
                 .filter((Lead.research_status.is_(None)) | (Lead.research_status != 'completed'))
                 .order_by(Lead.created_at.asc(), Lead.id.asc())
                 .limit(limit).all())
        for lead in leads:
            asyncio.run(enrich_lead(lead, db))
