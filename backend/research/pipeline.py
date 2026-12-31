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
import time
from typing import Any

from ai.analyzer import analyze_lead
from config import RESEARCH_GATE_ENABLED, RESEARCH_GATE_REQUIRE_GEMINI, RESEARCH_GATE_REQUIRE_WEBSITE
from database import Lead, ScrapeJob, SessionLocal, get_setting, Setting
from scrapers.jobspy_adapter import available as jobspy_available, scrape as scrape_jobspy
from scrapers.providers import crawl_with_fallback, public_search
from scrapers.estate_agents import is_agency, search_agents, match_manager, clean_url
from research.qualification import assess, contact_evidence, niche_match, geo_match, host, company_match, name_match, ROLE, phone, email, exclusion_keys
from scrapers.site_crawler import apply_crawl,contact_url_key,contact_candidate,canonical_contact_url
from research.company_registry import lookup_registry, exact_named_mail
from research.niche_role_adapter import role_candidates, agency_marker
from research.niche_profiles import get_profile
from research.research_cache import cached_search,cached_crawl
from research.directory_research import lookup_directory_contacts,apply_directory_contacts
from research.local_model import enabled as local_model_enabled,find_candidates as local_model_candidates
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
        haystack = re.findall(r'[a-z0-9]+', company.lower())
        common = sum(token in haystack for token in tokens)
        if common >= min(2, len(tokens)):
            matched.append(item)
    return matched


def _lead_dict(lead: Lead) -> dict:
    return {column.name: getattr(lead, column.name) for column in Lead.__table__.columns}


def _auto_qualify(lead: Lead, checks: dict, qualified_mode: bool) -> dict:
    result = assess(lead, checks)
    lead.qualification_status = result['status']
    lead.qualification_reason = '; '.join(result['reasons'])
    return {**result, 'mode': 'qualified' if qualified_mode else 'research'}


def _merge_crawl(base, extra):
    for key in ('pages','emails','phones','people','socials','errors'):
        target=base.setdefault(key,[])
        for value in extra.get(key,[]):
            if value not in target: target.append(value)
    if base.get('pages'): base['status']='partial' if base.get('errors') else 'completed'
    return base


async def _targeted_contact_research(lead, website_result, crawler, searcher):
    """Search missing contact fields, then read only matched official public pages.
    Search snippets are discovery hints, never evidence for a direct number."""
    company=lead.business_name or ''
    domain=host(lead.website)
    if not domain: return website_result, []
    queries=[f'site:{domain} "{company}" founder director owner team contact']
    if lead.decision_maker_name and (not lead.decision_maker_phone or not lead.decision_maker_email):
        queries.append(f'site:{domain} "{lead.decision_maker_name}" email telephone mobile')
    if not lead.decision_maker_name:
        queries.append(f'"{company}" founder director owner UK')
    async def lookup(q):
        try: return await asyncio.wait_for(searcher(q, 6), timeout=15)
        except Exception: return {'results':[]}
    responses=await asyncio.gather(*(lookup(q) for q in queries))
    results=[i for r in responses for i in r.get('results',[]) if isinstance(i,dict)]
    visited={contact_url_key(p.get('url')) for p in website_result.get('pages',[]) if p.get('url')}
    targets=[]
    for item in results:
        url=clean_url(item.get('url'))
        if url and host(url)==domain and contact_url_key(url) not in visited and contact_candidate(url) and contact_url_key(url) not in {contact_url_key(x) for x in targets}:
            targets.append(canonical_contact_url(url))
        text=f"{item.get('title','')} {item.get('snippet','')}"
        if lead.decision_maker_name and company_match(lead.decision_maker_name,text) and company_match(company,text):
            if url and host(url) in {'linkedin.com','uk.linkedin.com'} and '/in/' in url:
                lead.linkedin_profile=url
    for target in targets[:2]:
        try:
            extra=await asyncio.wait_for(crawler(target),timeout=15)
            # Keep same-domain page evidence only.
            extra['pages']=[p for p in extra.get('pages',[]) if host(p.get('url'))==domain]
            extra['people']=[p for p in extra.get('people',[]) if host(p.get('source'))==domain]
            _merge_crawl(website_result,extra)
        except Exception: pass
    apply_crawl(lead,website_result)
    return website_result, results


async def _job_signals(lead: Lead, searcher=None) -> tuple[str, dict]:
    """Use JobSpy first, then public search results as a no-key fallback."""
    query = f'"{lead.business_name}"'
    location = ', '.join(value for value in (lead.city, lead.country) if value) or 'United Kingdom'
    # LinkedIn repeatedly rate-limited this job; use public alternative boards.
    sites = ['indeed', 'glassdoor']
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
                      qualified_mode: bool = False, target: dict | None = None, preserve_status: bool = False) -> dict:
    """Run every configured public research check before a lead is surfaced."""
    started=time.monotonic()
    original_status=lead.status
    target=target or {}
    # Preserve research the user has already had independently verified.
    # Only value-matching, source-backed prior manual evidence is reusable.
    try:prior=json.loads(lead.research_checks or '{}')
    except (TypeError,ValueError):prior={}
    if isinstance(prior,dict) and prior.get('version')==6 and prior.get('independent_contact'):
        from research.contact_v6 import contact_assess,refresh_contact_card,build_checks,existing_keys,evidence_fresh
        from research.contact_v6_job import tracker,enhance
        rec=await refresh_contact_card(lead,prior)
        if not rec:
            # Unavailable or ambiguous source: keep the previous professional
            # contact fields and evidence for review, never erase them.
            prior['refresh']={'status':'needs_review','reason':'Original public contact card could not be reconfirmed'}
            prior['new_export_eligible']=False
            lead.qualification_status='needs_review';lead.qualification_reason=prior['refresh']['reason']
            lead.research_checks=json.dumps(prior,ensure_ascii=False);lead.research_status='completed';db.commit()
            return {'status':'completed','checks':prior}
        checks=build_checks(rec,lead.category,prior.get('fit',{}).get('requested_city','UK'),lead.country or 'UK')
        await enhance(rec,checks)
        old_values={k:getattr(lead,k,None) for k in ('email','phone','decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone','linkedin_profile','website')}
        for field in ('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone'):
            setattr(lead,field,rec[field])
        for k,field in (('business_email','email'),('business_phone','phone')):
            if rec.get(k):setattr(lead,field,rec[k])
            elif getattr(lead,field,None):
                item=prior.get('contact_evidence',{}).get(k,{})
                if evidence_fresh(item) and item.get('value')==getattr(lead,field,None):checks['contact_evidence'][k]=item
        if rec['socials']:lead.linkedin_profile='\n'.join(rec['socials'])
        if rec.get('website'):lead.website=rec['website']
        # The original caller notes, statuses and hiring records stay intact.
        checks['hiring_signals']=prior.get('hiring_signals',{'status':'not_checked','results':[]})
        if existing_keys(lead)&tracker(db):checks['duplicate']={'source':'master tracker / prior batches'}
        keys=existing_keys(lead)
        for other in db.query(Lead.id,Lead.business_name,Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone).filter(Lead.id!=lead.id).all():
            if keys&existing_keys(other):checks['duplicate']={'existing_lead_id':other.id};break
        result=contact_assess(lead,checks);full=assess(lead,checks)
        checks['contact_quality_v6']=contact_assess(lead,{**checks,'duplicate':None});checks['new_export_eligible']=result['status']=='contact_qualified';checks['qualification']=full
        changes=[{'field':k,'before':v,'after':getattr(lead,k,None),'reason':'reconfirmed public source'} for k,v in old_values.items() if v!=getattr(lead,k,None)]
        checks['field_history']=(prior.get('field_history',[])+changes)[-100:]
        checks['refresh']={'status':'verified','checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
        lead.qualification_status='qualified' if full['status']=='qualified' and result['status']=='contact_qualified' else result['status']
        lead.qualification_reason='; '.join(full['reasons'] if lead.qualification_status=='qualified' else result['reasons'])
        _append_sources(lead,[x['source_url'] for x in checks['contact_evidence'].values()]);lead.research_completed_at=datetime.datetime.utcnow()
        lead.research_checks=json.dumps(checks,ensure_ascii=False);lead.research_status='completed';db.commit()
        return {'status':'completed','checks':checks}
    manual=prior.get('manual_enrichment') if isinstance(prior,dict) else None
    old_values={k:getattr(lead,k,None) for k in ('email','phone','decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone','linkedin_profile')}

    if not RESEARCH_GATE_ENABLED:
        lead.qualification_status = 'needs_review'
        lead.research_status = 'completed'
        lead.status = original_status if preserve_status else 'new'
        db.commit()
        return {'status': 'completed', 'gate': 'disabled'}

    lead.qualification_status = 'needs_review'
    lead.research_status = 'researching'
    if not preserve_status: lead.status = 'researching'
    db.commit()
    checks: dict[str, Any] = {}
    if isinstance(prior,dict):
        for key in ('manual_audit_20261231','retained_agency_quality','prior_delivered_audit','suppressed','do_not_call','opt_out'):
            if key in prior:checks[key]=prior[key]
    source_urls: list[str] = []

    try:
        # 1. Website and public contact/social extraction.
        website_result = {'pages': [], 'people': [], 'emails': [], 'phones': [], 'socials': [], 'errors': [], 'status': 'no_website'}
        async def crawler(url):
            if website_crawler:return await website_crawler(url)
            return await cached_crawl(crawl_with_fallback,url)
        async def searcher(query,limit):
            if public_searcher:return await public_searcher(query,limit)
            return await cached_search(public_search,query,limit)
        job=db.get(ScrapeJob,lead.scrape_job_id) if getattr(lead,'scrape_job_id',None) else None
        requested_category=target.get('category') or (job.category if job else None) or lead.category
        requested_city=target.get('city') or (job.city if job else None) or lead.city or 'UK'
        policy=get_profile(requested_category)
        requested_country=target.get('country') or (job.country if job else None) or lead.country
        if not requested_country or str(requested_country).casefold() in {'unknown','global','remote'}:requested_country=policy.get('country','UK')
        checks['niche_profile']={'name':policy['name'],'phone_policy':policy['phone_policy'],'country':requested_country}
        if isinstance(prior,dict) and prior.get('discovery_category'):checks['discovery_category']=prior['discovery_category']
        if isinstance(prior,dict) and prior.get('directory_seed'):checks['directory_seed']=prior['directory_seed']
        if isinstance(prior,dict) and prior.get('directory_seed_record'):checks['directory_seed_record']=prior['directory_seed_record']
        if not lead.category and requested_category: lead.category=requested_category
        if not lead.city and requested_city: lead.city=requested_city
        if not lead.country or str(lead.country).casefold() in {"unknown","global","remote"}: lead.country=requested_country
        # Imported raw rows may not include a website. Resolve a public
        # official candidate only when the crawled evidence matches identity,
        # intended niche and location. Never fill an unverified URL.
        if not lead.website and lead.business_name and requested_category:
            result=await searcher(f'"{lead.business_name}" {requested_city} {requested_category} official website',6)
            tried=set()
            for item in result.get('results',[]):
                url=clean_url(item.get('url')); domain=host(url)
                if not domain or domain in tried or any(domain==x or domain.endswith('.'+x) for x in ('linkedin.com','facebook.com','instagram.com','yell.com','rightmove.co.uk','zoopla.co.uk','realtor.com','gov.uk','therequirementlist.com')): continue
                if not company_match(lead.business_name,str(item.get('title'))+' '+str(item.get('snippet'))): continue
                tried.add(domain)
                try: candidate=await asyncio.wait_for(crawler(url),timeout=45)
                except Exception: continue
                pages=[p for p in candidate.get('pages',[]) if host(p.get('url'))==domain]
                txt=' '.join(str(p.get('title',''))+' '+str(p.get('text','')) for p in pages)
                if pages and company_match(lead.business_name,txt) and niche_match(requested_category,txt) and geo_match(requested_country,requested_city,lead.address,txt):
                    lead.website=url
                    website_result=candidate
                    break
                if len(tried)>=2: break
        if lead.website:
            if not website_result.get('pages'): website_result = await crawler(lead.website)
            domain=host(lead.website)
            website_result['pages']=[p for p in website_result.get('pages',[]) if host(p.get('url'))==domain]
            website_result['people']=[p for p in website_result.get('people',[]) if host(p.get('source'))==domain]
            website_result['people'].extend(role_candidates(lead, website_result['pages']))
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
            social_urls = list(website_result.get('socials', []))
        else:
            lead.crawl_status = 'no_website'
            social_urls = []
            checks['website'] = {'status': 'no_website', 'provider': 'none', 'pages': 0}

        # Free public registry fallback: if no current official team card
        # identifies leadership, verify an exact UK company before using its
        # active officer name. Do not guess email addresses or personal phones.
        registry={'status':'not_needed','people':[]}
        if not lead.decision_maker_name and website_result.get('pages'):
            registry=await lookup_registry(lead,website_result['pages'])
            if registry.get('people'):
                person=registry['people'][0]
                # Prefer a published exact full-name business mailbox when one exists.
                for pe in registry['people']:
                    if exact_named_mail(pe['name'],website_result.get('emails',[]),host(lead.website)):
                        person=pe;break
                lead.decision_maker_name=person['name'];lead.decision_maker_title=person['title']
                source=registry['source_url'];source_urls.append(source)
                match=exact_named_mail(person['name'],website_result.get('emails',[]),host(lead.website))
                if match and match!=email(lead.email):lead.decision_maker_email=match
        targeted_results=[]
        if lead.website and not all((lead.decision_maker_name,lead.decision_maker_email,lead.decision_maker_phone)):
            async def targeted_crawler(url):
                if website_crawler:
                    # Production Maps wrapper accepts a single-page budget; test/injected readers remain supported.
                    import inspect
                    if 'max_pages' in inspect.signature(website_crawler).parameters:
                        return await cached_crawl(lambda u:website_crawler(u,max_pages=1),url)
                    return await website_crawler(url)
                return await cached_crawl(lambda u:crawl_with_fallback(u,max_pages=1),url)
            website_result, targeted_results = await _targeted_contact_research(lead,website_result,targeted_crawler,searcher)
            website_result['people'].extend(role_candidates(lead, website_result.get('pages',[])))
            apply_crawl(lead,website_result)
            source_urls.extend(p.get('url') for p in website_result.get('pages',[]))
        if lead.website:
            checks['website'].update({'status':website_result.get('status','failed'),'pages':len(website_result.get('pages',[])),'emails':len(website_result.get('emails',[])),'people':len(website_result.get('people',[])),'errors':website_result.get('errors',[])})
        checks['company_registry']=registry
        # 2. Public decision-maker and social-profile search.
        decision_query = (f'"{lead.business_name}" founder owner director CEO '
                          f'site:linkedin.com/in OR site:linkedin.com/company OR site:facebook.com OR site:instagram.com')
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
        # A search result must explicitly name the company, person and role.
        manager_source = match_manager(lead, decision_results)
        if lead.decision_maker_name:
            for item in decision_results:
                url=clean_url(item.get('url'))
                content=f"{item.get('title','')} {item.get('snippet','')}"
                if url and host(url) in {'linkedin.com','uk.linkedin.com'} and '/in/' in url and company_match(lead.business_name,content) and company_match(lead.decision_maker_name,content):
                    lead.linkedin_profile=url
                    social_urls.append(url)
                    break
        # Fallback to the official company social account, never an unmatched
        # personal account found in general search results.
        if not lead.linkedin_profile:
            social_candidates=[u for u in social_urls if isinstance(u,str) and
                               ((host(u)=='linkedin.com' and '/company/' in u) or
                                (host(u) in {'facebook.com','instagram.com'} and not any(x in u for x in ('sharer','share.php','/share/','/p/','/reel/'))))]
            if social_candidates:
                lead.linkedin_profile=next((u for u in social_candidates if '/company/' in u),social_candidates[0])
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

        # Optional, explicitly enabled local inference assists only extraction
        # from already crawled official pages for a known person. It cannot
        # invent contacts, change identity, or use paid APIs.
        checks['local_model']={'status':'disabled','paid':False}
        if local_model_enabled() and lead.decision_maker_name and not all((lead.decision_maker_email,lead.decision_maker_phone)):
            candidates=await local_model_candidates(website_result.get('pages',[]),host(lead.website),lead.decision_maker_name,country=lead.country or 'UK')
            if candidates:
                _merge_crawl(website_result,{'people':candidates})
                apply_crawl(lead,website_result)
            checks['local_model']={'status':'evidence_found' if candidates else 'no_verified_candidate','candidates':len(candidates),'paid':False}
        # Evidence for each field, rather than credit for a name alone.
        checks['contact_evidence']=contact_evidence(lead,website_result)
        # Company-registry evidence establishes the active business role only.
        # Named work mail must also be present as an exact full-name mailbox
        # on the company's own public site; no generated or guessed values.
        if registry.get('status')=='matched' and any(name_match(p.get('name'),lead.decision_maker_name) for p in registry.get('people',[])):
            from datetime import timezone
            stamp=datetime.datetime.now(timezone.utc).isoformat()
            for key in ('decision_maker_name','decision_maker_title'):
                checks['contact_evidence'].setdefault(key,{'value':getattr(lead,key), 'source_url':registry['source_url'],'checked_at':stamp,'basis':'companies_house_active_officer'})
            match=exact_named_mail(lead.decision_maker_name,website_result.get('emails',[]),host(lead.website))
            if match and match==email(lead.decision_maker_email):
                pg=next((p for p in website_result.get('pages',[]) if match in {email(e) for e in p.get('emails',[])}),None)
                if pg:checks['contact_evidence']['decision_maker_email']={'value':match,'source_url':pg['url'],'checked_at':stamp,'basis':'published_full_name_work_mailbox_and_registry_role'}

        # A refresh must not wipe independently sourced evidence from an
        # earlier manual sync. Reuse only exact still-matching values; avoid
        # combining one person's verified contacts with another person's name.
        if isinstance(manual,dict) or (isinstance(prior,dict) and prior.get('contact_evidence')):
            if isinstance(manual,dict):checks['manual_enrichment']=manual
            previous_evidence=prior.get('contact_evidence',{})
            mapping={'business_email':'email','business_phone':'phone','decision_maker_name':'decision_maker_name','decision_maker_title':'decision_maker_title','decision_maker_email':'decision_maker_email','decision_maker_phone':'decision_maker_phone'}
            from research.qualification import valid_source
            current=checks['contact_evidence']
            for key,field in mapping.items():
                item=previous_evidence.get(key,{})
                value=old_values[field]
                if not value or not isinstance(item,dict) or not valid_source(item.get('source_url')):continue
                # Source evidence must refer to a matching value and the same name.
                normalize=lambda v: phone(v,lead.country or 'UK') if 'phone' in key else email(v) if 'email' in key else str(v or '').strip().casefold()
                if normalize(value)!=normalize(item.get('value')):continue
                if key.startswith('decision_maker_') and not name_match(lead.decision_maker_name,old_values['decision_maker_name']):continue
                if key not in current and (not getattr(lead,field,None) or normalize(value)==normalize(getattr(lead,field,None))):
                    setattr(lead,field,value);current[key]=item
                    source_urls.append(item['source_url'])
            if not lead.linkedin_profile and old_values['linkedin_profile'] and name_match(lead.decision_maker_name,old_values['decision_maker_name']):
                lead.linkedin_profile=old_values['linkedin_profile']
        pages=website_result.get('pages',[])
        website_text=' '.join(' '.join(str(p.get(k) or '') for k in ('title','description','text')) for p in pages)
        checks['fit']={
            'identity':company_match(lead.business_name,website_text),
            'niche':niche_match(requested_category,website_text,lead.category) or (get_profile(requested_category)['name']=='Ecommerce' and any(p.get('retail_controls') for p in pages)),
            'geography':geo_match(requested_country,requested_city,lead.address,website_text),
            'requested_category':requested_category,'requested_city':requested_city,'requested_country':requested_country,
        }
        # Public industry directory search after official identity and role evidence.
        # A directory can fill a missing named route, but not substitute for
        # official website identity, geography or niche evidence.
        if all(checks['fit'].get(k) for k in ('identity','niche','geography')) and not all((lead.decision_maker_name,lead.decision_maker_email,lead.decision_maker_phone)):
            try:directory=await asyncio.wait_for(lookup_directory_contacts(lead,requested_category,searcher,seed_url=prior.get('directory_seed') if isinstance(prior,dict) else None,verified_person={'name':lead.decision_maker_name,'title':lead.decision_maker_title} if checks['contact_evidence'].get('decision_maker_name') and checks['contact_evidence'].get('decision_maker_title') else None),timeout=55)
            except Exception as exc:directory={'status':'unavailable','matches':[],'pages_checked':0,'errors':[{'error':type(exc).__name__}],'paid':False}
            seed=checks.get('directory_seed_record')
            if isinstance(seed,dict) and host(seed.get('website'))==host(lead.website) and company_match(lead.business_name,seed.get('name','')) and any(m.get('source')==seed.get('source') for m in directory.get('matches',[])):
                # Only retain the seed if the original directory was freshly matched.
                checks['directory_seed_used']=True
            changed=apply_directory_contacts(lead,checks,directory)
            checks['directory_research']={'status':directory['status'],'pages_checked':directory['pages_checked'],'errors':directory['errors'],'new_fields':changed,'paid':False}
            for item in checks['contact_evidence'].values():
                if item.get('basis')=='matched_public_directory_contact_card':source_urls.append(item['source_url'])
        else:
            checks['directory_research']={'status':'not_needed','pages_checked':0,'new_fields':[],'paid':False}
        if getattr(lead,'id',None):
            exclusions=db.query(Setting).filter_by(key='tracker_exclusion_keys_v2').first()
            if exclusions and exclusion_keys(lead.business_name,lead.website,lead.phone,lead.country or 'UK',business_email=lead.email,decision_email=lead.decision_maker_email,decision_phone=lead.decision_maker_phone) & set(json.loads(exclusions.value or '[]')):
                checks['duplicate']={'source':'imported master tracker'}
            domain=host(lead.website)
            number=phone(lead.phone,lead.country or '')
            from research.qualification import company_key
            # Only qualify one record per domain/business phone. Shared team
            # domains are deliberately held for review, not deleted.
            name=company_key(lead.business_name)
            business_mail=email(lead.email)
            dm_mail=email(lead.decision_maker_email)
            dm_number=phone(lead.decision_maker_phone,lead.country or '')
            for other in db.query(Lead.id,Lead.website,Lead.phone,Lead.business_name,Lead.email,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.country).filter(Lead.id<lead.id).all():
                other_country=(other.country or lead.country or 'UK')
                if (domain and host(other.website)==domain) or (number and phone(other.phone,other_country)==number) or (name and name==company_key(other.business_name)) or (business_mail and email(other.email)==business_mail) or (dm_mail and email(other.decision_maker_email)==dm_mail) or (dm_number and phone(other.decision_maker_phone,other_country)==dm_number):
                    checks['duplicate']={'existing_lead_id':other.id}
                    break
        # Agency qualification is separate from direct-contact export eligibility.
        marker=agency_marker(lead,checks,pages,targeted_results)
        if marker:
            checks['agency_quality']=marker
        elif isinstance(prior.get('agency_quality'),dict):
            # Preserve only a still-valid audited fallback; never recreate it
            # from an incomplete search or stale mismatched identity.
            from research.dashboard_quality import classify
            held={**checks,'agency_quality':prior['agency_quality']}
            if classify(lead,held).get('agency_qualified'):checks['agency_quality']=prior['agency_quality']
        # 3. Hiring signals from JobSpy and public search fallbacks.
        if lead.decision_maker_name and (lead.decision_maker_phone or lead.decision_maker_email):
            hiring_provider, hiring = await _job_signals(lead, searcher)
        else:
            hiring_provider,hiring='none',{'status':'deferred_missing_contact','results':[],'errors':[]}
        lead.hiring_status = 'Hiring' if hiring.get('results') else 'Unknown'
        lead.hiring_details = json.dumps({'provider': hiring_provider, **hiring}, ensure_ascii=False)
        source_urls.extend(item.get('url') for item in hiring.get('results', []) if isinstance(item, dict))
        checks['hiring_signals'] = {'provider': hiring_provider, **hiring}

        # Local/free mode never calls paid AI simply because a key is present.
        checks['gemini'] = {'status': 'skipped_free_mode'}
        checks['openai_research'] = {'status': 'skipped_free_mode'}
        _pitch_notes(lead, checks)

        _append_sources(lead, source_urls)
        from research.contact_v6 import contact_assess
        checks['contact_quality_v6'] = contact_assess(lead,{**checks,'duplicate':None})
        checks['new_export_eligible'] = contact_assess(lead,checks)['status']=='contact_qualified'
        checks['contact_quality'] = assess(lead,{**checks,'duplicate':None})
        checks['qualification'] = _auto_qualify(lead, checks, qualified_mode)
        checks['field_changes']=[{'field':key,'before':old,'after':getattr(lead,key,None),'reason':'new source-backed value or unverified prior value moved to audit'} for key,old in old_values.items() if old!=getattr(lead,key,None)]
        checks['field_history']=(prior.get('field_history',[]) + checks['field_changes'])[-100:] if isinstance(prior,dict) else checks['field_changes']
        checks['run_metrics']={'elapsed_seconds':round(time.monotonic()-started,2),'paid':False,'revision':6}
        lead.research_checks = json.dumps(_json_safe(checks), ensure_ascii=False)
        required_failed = (
            (RESEARCH_GATE_REQUIRE_WEBSITE and checks['website'].get('status') in {'failed', 'no_website'})

        )
        if required_failed:
            lead.qualification_status='needs_review'
        lead.research_status = 'blocked' if required_failed else 'completed'
        lead.status = original_status if preserve_status else ('new' if lead.research_status == 'completed' else 'researching')
        lead.research_completed_at = datetime.datetime.utcnow()
        db.commit()
        return {'status': lead.research_status, 'checks': checks}
    except Exception as exc:
        checks['pipeline'] = {'status': 'failed', 'error': type(exc).__name__}
        lead.research_checks = json.dumps(_json_safe(checks), ensure_ascii=False)
        lead.research_status = 'blocked'
        lead.qualification_status = 'needs_review'
        lead.status = original_status if preserve_status else 'researching'
        lead.research_completed_at = datetime.datetime.utcnow()
        db.commit()
        return {'status': 'blocked', 'checks': checks}


def process_job_leads(job_id: int, qualified_mode: bool = False, force: bool = False):
    """Research a job's leads with bounded concurrency and independent sessions."""
    with SessionLocal() as db:
        leads = db.query(Lead.id, Lead.research_status, Lead.qualification_status, Lead.research_checks).filter(Lead.scrape_job_id == job_id).all()
        lead_ids = [lead_id for lead_id, status, qualification, checks in leads if force or status != 'completed' or qualification != 'qualified' or '"version": 5' not in (checks or '')]

    async def process_all():
        semaphore = asyncio.Semaphore(3)

        async def process_one(lead_id):
            async with semaphore:
                with SessionLocal() as db:
                    lead = db.get(Lead, lead_id)
                    if lead:
                        await enrich_lead(lead, db, qualified_mode=qualified_mode, preserve_status=force)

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
            payload=json.loads(job.task_payload or '{}')
            if qualified_mode:
                payload['qualified_count']=job.leads_found
                limit=payload.get('limit')
                if limit and job.leads_found<limit: job.error_message=f'Qualified {job.leads_found} of {limit} requested; incomplete candidates retained for review.'
                elif limit: job.error_message=None
                job.task_payload=json.dumps(payload)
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
            asyncio.run(enrich_lead(lead, db, qualified_mode=True, preserve_status=True))

def process_existing_leads(ids, target, progress):
    """V7: enrich existing saved rows, with no new-record exclusion gate."""
    from research.existing_v7 import enrich
    async def run():
        semaphore=asyncio.Semaphore(5)
        async def one(lead_id):
            async with semaphore:
                try:
                    with SessionLocal() as db:
                        lead=db.get(Lead,lead_id)
                        if not lead:
                            progress('missing');return
                        result=await enrich(lead,db,target=target)
                        progress(result)
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).warning("V7 lead %s failed: %s",lead_id,type(exc).__name__)
                    progress('failed')
        await asyncio.gather(*(one(i) for i in ids))
    asyncio.run(run())
