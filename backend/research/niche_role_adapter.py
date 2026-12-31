"""Bounded first-party leadership-text adapter; never invents work routes."""
from __future__ import annotations
import re
from urllib.parse import urlsplit
from research.qualification import host, company_match, norm, valid_source
from research.niche_profiles import get_profile

_PROFILES = {"Ecommerce", "Real Estate"}
_STORY = re.compile(r"(?:about|our-story|meet-the-team|leadership|our-people|management|founder|directors|team|who-we-are)", re.I)
_NAME = r"[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?(?:\s+[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?){1,3}"
_ROLE = r"Managing Director|Creative Director|Co-Founder|Co-founder|Founder|Director|Owner|Chief Executive Officer|CEO|Principal|Managing Partner|Branch Manager"
_PATTERNS = [
    re.compile(r"\b(?:Meet our|Meet the|Our|Your)\s+(?P<role>(?i:co-founder|founder|owner|managing director|branch manager))\s*[:,–—-]\s*(?P<name>"+_NAME+r")(?=$|[,.;!|]|\s+(?:is|has|runs|leads|Email|Contact)\b)"),
    re.compile(r"\b(?P<role>"+_ROLE+r")\s*[:–—]\s*(?P<name>"+_NAME+r")(?=$|[,.;!|]|\s+(?:is|has|runs|leads|Email|Contact)\b)"),
    re.compile(r"\bName:\s*(?P<name>"+_NAME+r")\s+Position:\s*(?P<role>"+_ROLE+r")(?=\s+(?:Profile|Biography|Bio|Email|Contact):|[,.;]|$)"),
    re.compile(r"\b(?P<name>"+_NAME+r")\s*[(]\s*(?P<role>"+_ROLE+r")\s*[)]"),
    re.compile(r"\b(?P<name>"+_NAME+r")\s*[,–—-]\s*(?P<role>"+_ROLE+r")(?=[,.!;|]|$|\s+(?:Sound Off|Contact|Read more|Email|About|Our|How We Work)\b)"),
    re.compile(r"\b(?P<role>(?:Co-)?Founder|Owner|Managing Director)\s+(?P<name>"+_NAME+r")(?=\s+(?:is|leads|runs|heads|oversees|manages)\b|[,.;])"),
    re.compile(r"\b(?:our current|our)\s+(?P<role>owner|founder|managing director|director),?\s+(?P<name>"+_NAME+r")(?=[,.;]|\s+(?:is|leads|runs|heads|oversees|manages)\b)", re.I),
    re.compile(r"\b(?P<name>"+_NAME+r")\s+is\s+(?:our|the)\s+(?P<role>founder|owner|managing director|director|chief executive officer|CEO)\b"),
]
_BAD = re.compile(r"\b(?:former|previous|retired|late|deceased|past|assistant|deputy|member|guild|association|society|interview|guest|consultant)\b", re.I)
_BAD_NAME = re.compile(r"\b(?:our|the|company|team|about|contact|meet|founder|director|owner|position|name|profile|british|london|united|kingdom|shop|story|read|more|current)\b",re.I)
def role_candidates(lead, pages):
    """Return only explicit, current role/name evidence on a matched business's own page."""
    from research.uk_sources import RULES
    supported = RULES if getattr(lead,'source',None)=='approved_websites' else _PROFILES
    if get_profile(getattr(lead,'category',''))['name'] not in supported:return []
    domain=host(getattr(lead,'website',''))
    if not domain:return []
    matched=[p for p in pages if host(p.get('url'))==domain and valid_source(p.get('url'))]
    if not company_match(getattr(lead,'business_name',''),' '.join(str(p.get(k) or '') for p in matched for k in ('title','description','text'))):return []
    out={}
    for page in matched:
        u=page.get('url','')
        if host(u)!=domain or not valid_source(u) or not u.startswith('https://') or not _STORY.search(urlsplit(u).path):continue
        txt=str(page.get('text') or '')
        for pat in _PATTERNS:
            for m in pat.finditer(txt):
                n=m.group('name').strip();role=m.group('role').strip().title()
                if not re.fullmatch(_NAME,n) or _BAD_NAME.search(n) or len(norm(n).split())<2:continue
                before=txt[max(0,m.start()-60):m.start()]
                after=txt[m.end():m.end()+45]
                if _BAD.search(before[-30:]+' '+after):continue
                excerpt=m.group(0)
                out.setdefault((norm(n),norm(role)),{'name':n,'title':role,'source':u,'email':'','evidence_excerpt':excerpt})
    return list(out.values())


def agency_marker(lead, checks, pages, targeted_results):
    """Separate agency tier. Do not equate missing direct contact with a verified one."""
    from datetime import datetime, timezone
    from research.qualification import UK, phone, email, ROLE, shared_email, name_match
    if get_profile(getattr(lead,'category',''))['name'] not in _PROFILES:return None
    if str(getattr(lead,'country','')).lower() not in UK:return None
    if checks.get('duplicate') or not all(checks.get('fit',{}).get(k) is True for k in ('identity','niche','geography')):return None
    name=getattr(lead,'decision_maker_name','') or '';title=getattr(lead,'decision_maker_title','') or ''
    if not re.fullmatch(_NAME,name) or _BAD_NAME.search(name) or not ROLE.search(title) or _BAD.search(title):return None
    domain=host(getattr(lead,'website',''));ev=checks.get('contact_evidence',{})
    official=[p for p in pages if host(p.get('url'))==domain and str(p.get('url','')).startswith('https://')]
    if len({p['url'] for p in official})<2:return None
    if not any(_STORY.search(urlsplit(p['url']).path) for p in official):return None
    if not any(re.search(r'contact|office|branch|support',urlsplit(p['url']).path,re.I) for p in official):return None
    def exact(field,value,normalizer):
        e=ev.get(field,{})
        return bool(normalizer(value) and normalizer(value)==normalizer(e.get('value')) and valid_source(e.get('source_url')) and str(e.get('source_url')).startswith('https://'))
    if not exact('decision_maker_name',name,norm) or not exact('decision_maker_title',title,norm):return None
    if ev['decision_maker_name']['source_url']!=ev['decision_maker_title']['source_url']:return None
    if phone(getattr(lead,'decision_maker_phone',None),'UK') and email(getattr(lead,'decision_maker_email',None)):return None
    # Registry membership alone does not document a direct-contact search.
    # Unrelated search output, blocked requests and empty results do not prove
    # that a second discovery lane was meaningfully tried.
    related=[v for v in targeted_results if valid_source(v.get('url')) and (host(v['url'])==domain or company_match(getattr(lead,'business_name',''),str(v.get('title',''))+' '+str(v.get('snippet',''))) and name_match(name,str(v.get('title',''))))]
    registry=checks.get('company_registry',{})
    registry_match=registry.get('status')=='matched' and any(name_match(p.get('name'),name) for p in registry.get('people',[]))
    if not related:return None
    from research.safeguards import suitable
    if not suitable(phone(getattr(lead,'phone',None),'UK'), ev.get('business_phone',{}).get('excerpt','')):return None
    value=lead.phone
    if not exact('business_phone',value,lambda v:phone(v,'UK')):return None
    route=ev['business_phone']['source_url']
    if host(route)!=domain:return None
    return {'version':1,'status':'verified','subtype':'agency_qualified','direct_contact_status':'attempted_unavailable','country':'UK',
                'decision_maker_name':name,'decision_maker_title':title,'business_source':official[0]['url'],
                'identity_source':ev['decision_maker_name']['source_url'],'route_source':route,'route_type':'business_phone','route_value':value,
                'audited_at':datetime.now(timezone.utc).isoformat(),'attempts':{'official_pages':len(official),'related_search_results':len(related),'registry_match':bool(registry_match)}}
