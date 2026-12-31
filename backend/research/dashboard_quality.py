"""Dashboard-only classification of saved contact completeness.
Scraper eligibility, source verification, and export rules are deliberately unchanged.
"""
from __future__ import annotations
import json,re
from datetime import datetime
from research.qualification import UK,ROLE,phone,email,shared_email,norm,explicit_non_uk_address,valid_source,assess
from research.contact_v6 import named, named_mail, contact_assess
from research.niche_profiles import get_profile, CONFIG_PATH
from functools import lru_cache

@lru_cache(maxsize=256)
def _dashboard_profile(category,mtime):
    return get_profile(category)

def parse_checks(lead):
    try:
        c=getattr(lead,'research_checks',None)
        if isinstance(c,dict):return c
        c=json.loads(c or '{}')
        return c if isinstance(c,dict) else {}
    except (ValueError,TypeError):return {}

def _g(lead,key):
    return str(getattr(lead,key,None) or '').strip()

_SOLO=re.compile(r'\b(?:sole\s+(?:trader|agent|proprietor)|self[- ]employed|independent\s+(?:estate|letting|property|business|agent|broker|consultant))\b',re.I)
_PERSONAL=re.compile(r'\b(?:personal\s+estate\s+agent|local\s+(?:exp|kw|iad)\s+agent|partner\s+agent|property\s+expert|letting\s+expert)\b',re.I)
_NETWORK=re.compile(r'\b(?:exp|keller\s+williams|iad|tauk|the\s+agency\s+uk|hortons|avocado\s+property|the\s+property\s+experts|the\s+letting\s+experts|the\s+avenue)\b',re.I)
_LEADERSHIP=re.compile(r'\b(?:owner|proprietor|founder|director|principal|partner|chief|ceo|president|head of|branch manager|practice manager|registered manager|general manager)\b',re.I)
_BAD_ROLE=re.compile(r'\b(?:assistant\s+to|personal\s+assistant|secretary|administrator|sales\s+negotiator|receptionist|assistant\s+manager)\b',re.I)
_PLACEHOLDER=re.compile(r'\b(?:unknown|unverified|not found|not available|none|n/a|tbc|test|decision maker|business owner|manager|director|owner|team)\b',re.I)

def _valid_name(name):
    # Require a full name to avoid treating placeholders as verified people.
    return len(norm(name).split())>=2 and named(name) and not _PLACEHOLDER.search(name)

def _exact_evidence(checks,key,value,normalizer):
    items=checks.get('contact_evidence',{})
    e=items.get(key) if isinstance(items,dict) else None
    return isinstance(e,dict) and valid_source(e.get('source_url')) and normalizer(e.get('value'))==normalizer(value) and bool(normalizer(value))

def _agency_quality(lead,checks,name,role,role_ok,profile):
    # This is an explicitly audited fallback, never a strict contact/export flag.
    m=checks.get('agency_quality')
    if not isinstance(m,dict) or m.get('version')!=1 or m.get('status')!='verified' or m.get('subtype')!='agency_qualified' or m.get('direct_contact_status')!='attempted_unavailable':return False
    if checks.get('duplicate') or _g(lead,'qualification_status')=='duplicate' or profile.get('enabled') is False or not _valid_name(name) or not role_ok:return False
    if _g(lead,'country').lower() not in UK or str(m.get('country','')).lower() not in UK or explicit_non_uk_address(_g(lead,'address')) or explicit_non_uk_address(_g(lead,'city')):return False
    if not _g(lead,'business_name') or norm(m.get('decision_maker_name'))!=norm(name) or norm(m.get('decision_maker_title'))!=norm(role):return False
    fit=checks.get('fit')
    if not isinstance(fit,dict) or not all(fit.get(k) is True for k in ('identity','niche','geography')):return False
    if not all(valid_source(m.get(k)) and str(m[k]).startswith('https://') for k in ('business_source','identity_source','route_source')):return False
    try:
        stamp=datetime.fromisoformat(str(m.get('audited_at','')).replace('Z','+00:00'))
        if stamp.tzinfo is None:return False
    except (ValueError,TypeError):return False
    if not _exact_evidence(checks,'decision_maker_name',name,norm) or not _exact_evidence(checks,'decision_maker_title',role,norm):return False
    route=m.get('route_type')
    if route=='business_phone':
        field='business_phone';value=_g(lead,'phone');normalizer=lambda v:phone(v,'UK')
    elif route=='business_email':
        field='business_email';value=_g(lead,'email');normalizer=email
    elif route=='named_email':
        field='decision_maker_email';value=_g(lead,'decision_maker_email');normalizer=email
    else:return False
    if not normalizer(value) or normalizer(m.get('route_value'))!=normalizer(value) or not _exact_evidence(checks,field,value,normalizer):return False
    return checks['contact_evidence'][field]['source_url']==m['route_source']


def classify(lead,checks=None):
    checks=parse_checks(lead) if checks is None else checks
    status=_g(lead,'qualification_status');country=_g(lead,'country').lower()
    name=_g(lead,'decision_maker_name');role=_g(lead,'decision_maker_title')
    company=_g(lead,'business_name')
    dm_phone=phone(_g(lead,'decision_maker_phone'),'UK');bp=phone(_g(lead,'phone'),'UK')
    dm_email=email(_g(lead,'decision_maker_email'));be=email(_g(lead,'email'))
    # A dedicated direct landline is valid; freephone, premium, personal-number and
    # switchboard-shaped shared fields aren't attributed to an individual.
    direct=bool(dm_phone and re.fullmatch(r'0(?:[12]\d{9}|7[1-5789]\d{8})',dm_phone))
    sole=bool(_SOLO.search(role) or checks.get('independent_contact') or (_PERSONAL.search(role) and (_NETWORK.search(company) or norm(name) in norm(company) and bool(name))))
    profile=_dashboard_profile(_g(lead,'category'),CONFIG_PATH.stat().st_mtime_ns)
    role_ok=bool((ROLE.search(role) or sole) and not _BAD_ROLE.search(role))
    named_email=bool(dm_email and not shared_email(dm_email) and (named_mail(dm_email,name) or _exact_evidence(checks,'decision_maker_email',dm_email,email)))
    explicit_phone=_exact_evidence(checks,'decision_maker_phone',dm_phone,lambda v:phone(v,'UK'))
    leadership=bool(_LEADERSHIP.search(role) and role_ok and _valid_name(name))
    # User-confirmed single-route exception on saved dashboard data. An assigned
    # named decision-maker phone may also be their published business line; the
    # strict evidence/export engine remains unchanged. A business-only number
    # is not silently copied to a regular director's direct-phone field.
    attributed_shared=sole or leadership or explicit_phone
    if not dm_phone and bp and sole and named_email:
        dm_phone=bp;direct=bool(re.fullmatch(r'0(?:[12]\d{9}|7[1-5789]\d{8})',bp))
    single_route=bool(dm_phone and (not bp or dm_phone==bp))
    reason=[]
    if status=='rejected':
        return {'tier':'rejected','reason':'Rejected by review','evidence_verified':False,'full_evidence_verified':False,'sole_agent':sole,'single_route':single_route}
    if country not in UK or explicit_non_uk_address(_g(lead,'address')) or explicit_non_uk_address(_g(lead,'city')):reason.append('Outside UK or location not established')
    if profile.get('enabled') is False:reason.append('Niche disabled')
    if not company:reason.append('Business identity missing')
    if not _valid_name(name):reason.append('Named decision maker missing or ambiguous')
    if not role_ok:reason.append('Decision-maker role missing or ambiguous')
    if not direct:reason.append('Valid attributed work phone missing')
    if direct and dm_phone==bp and not attributed_shared:reason.append('Decision-maker phone repeats the business line')
    if sole and not named_email:reason.append('Independent agent needs own named work email')
    if not sole and not (_g(lead,'website') or bp or be):reason.append('Business identity lacks a website or contact route')
    # Source-backed flags remain independent of the new saved-data display tier.
    source_verified=False;full_verified=False
    if _g(lead,'research_status')=='completed' and status in ('qualified','contact_qualified'):
        try:
            full_verified=status=='qualified' and assess(lead,checks)['status']=='qualified'
            source_verified=bool(full_verified or contact_assess(lead,checks)['status']=='contact_qualified')
        except (ValueError,TypeError,AttributeError):pass
    agency=False
    if reason and not source_verified and _agency_quality(lead,checks,name,role,role_ok,profile):
        tier='qualified';agency=True;message='Agency-qualified: verified UK business, named decision-maker and published route; direct contact unavailable'
    elif reason:tier='needs_review';message='; '.join(reason)
    else:
        full=bool(bp and be and named_email and bp!=dm_phone and be!=dm_email)
        tier='fully_enriched' if full else 'qualified'
        if full:message='Separate business and named decision-maker phone and email present'
        elif sole:message='Independent agent has own named work email and phone'
        elif single_route:message='Named owner/director or decision maker has one assigned work number; separate business routes not complete'
        else:message='Named decision-maker and direct work phone present; full business contact enrichment pending'
    if tier in ('qualified','fully_enriched') and not source_verified and not agency:message+=' (saved data; independent source verification pending)'
    return {'tier':tier,'subtype':'agency_qualified' if agency else tier,'agency_qualified':agency,'reason':message,'evidence_verified':source_verified,'full_evidence_verified':full_verified,'sole_agent':sole,'single_route':single_route}
