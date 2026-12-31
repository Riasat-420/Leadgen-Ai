"""Public directory adapters: restricted sources, evidence-first.
Search results are hints. The source page is fetched only if its configured
host/path is public and robots permits it. A real company website link and
company heading are required before any named contacts can be used.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit,urljoin,urldefrag
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from research.niche_profiles import get_profile
from research.qualification import company_match,company_key,host,name_match,valid_source,phone,email,shared_email,norm,ROLE
from research.research_cache import CACHE
from scrapers.site_crawler import public_url,parse_page

AGENT='LeadGen-AI public research/1.0'
IGNORED={'facebook.com','linkedin.com','instagram.com','x.com','twitter.com','youtube.com','gov.uk','google.com','google.co.uk','maps.google.com','what3words.com'}


def allowed_source(url,source):
    if not source.get('enabled') or not valid_source(url):return False
    try:
        u=urlsplit(url)
        return u.scheme=='https' and not u.username and not u.password and host(url)==host(source.get('url')) and bool(source.get('detail_path')) and u.path.startswith(source['detail_path'])
    except ValueError:return False


async def fetch_public_source(url,source):
    if not allowed_source(url,source):raise ValueError('Public directory source is not enabled or allowed')
    # Do not follow redirects into logins, another domain, or forbidden pages.
    async with httpx.AsyncClient(follow_redirects=False,timeout=7,headers={'User-Agent':AGENT,'Accept':'text/html,application/xhtml+xml'}) as client:
        parts=urlsplit(url); base=f'{parts.scheme}://{parts.netloc}'
        async def robots():
            await public_url(base+'/robots.txt'); await CACHE.rate_limit(base)
            r=await client.get(base+'/robots.txt')
            if r.status_code==404:return []
            if r.status_code!=200:raise ValueError('Robots rules unavailable')
            return r.text[:100000].splitlines()
        lines=await CACHE.get('robots',base,robots,successful=lambda v:isinstance(v,list),ttl=3600)
        rp=RobotFileParser();rp.parse(lines)
        async def read():
            current=url
            for redirect in range(3):
                if not allowed_source(current,source) or not rp.can_fetch(AGENT,current):raise ValueError('Directory page is restricted')
                await public_url(current);await CACHE.rate_limit(current)
                async with client.stream('GET',current) as r:
                    if r.is_redirect:
                        current=urljoin(current,r.headers.get('location',''));continue
                    r.raise_for_status()
                    if 'html' not in r.headers.get('content-type','').lower():raise ValueError('Only public HTML source pages supported')
                    content=bytearray()
                    async for chunk in r.aiter_bytes():
                        content.extend(chunk)
                        if len(content)>min(3_000_000,max(1_500_000,int(source.get('max_bytes',1_500_000)))):raise ValueError('Directory page exceeds byte limit')
                    return {'url':str(r.url),'html':bytes(content).decode(r.encoding or 'utf-8','replace')}
            raise ValueError('Too many redirects')
        return await CACHE.get('directory',url,read,successful=lambda v:bool(v.get('html')),ttl=900)


def _business_links(soup,url):
    """Only official website links explicitly labelled or marked as Website."""
    out=[]
    for a in soup.select('a[href]'):
        v=urldefrag(urljoin(url,a['href']))[0];d=host(v)
        if not valid_source(v) or not d or d==host(url) or any(d==x or d.endswith('.'+x) for x in IGNORED):continue
        label=a.get_text(' ',strip=True)+' '+str(a.get('title',''))+' '+str(a.get('aria-label',''))
        href_text=a.get_text(' ',strip=True)
        if re.search(r'\b(?:website|visit site|visit online|official site|web site)\b',label,re.I) or (d in href_text.lower() and not ('@' in href_text)) or a.get('itemprop')=='url':
            if d not in [host(x) for x in out]:out.append(v)
    return out


def parse_directory_page(html,url,source,company=None,website=None,known_person=None):
    """Accept only singleton, company-specific listing with a corroborating website.
    Named contact cards inherit their own role from parser—not directory-wide
    emails or phone numbers. A directory role page alone is not qualification.
    """
    if not allowed_source(url,source):return None
    soup=BeautifulSoup(html,'lxml')
    # Parser recovery can discard malformed trailing login controls. Fail closed:
    # also inspect the HTML token in the page as received.
    if soup.select_one('input[type=password]') or re.search(r'''<input\b[^>]*\btype\s*=\s*['"]?password\b''', html, re.I):return None
    headings=[x.get_text(' ',strip=True) for x in soup.select('h1,h2,h3,h4,h5,h6') if 3<len(x.get_text(' ',strip=True))<150]
    links=_business_links(soup,url)
    if company:
        if not any(company_key(company)==company_key(h) or company_match(company,h) for h in headings):return None
        if not website or host(website) not in {host(v) for v in links}:return None
        # A listing must identify a single business; don't cross-attribute
        # contacts from multi-company indexes even when our domain is on it.
        if len({host(v) for v in links})!=1:return None
        matched=next(x for x in links if host(x)==host(website)); name=company
    else:
        # New candidate discovery demands one unambiguous link and a company
        # heading, never a search-result headline or an arbitrary nearby link.
        if len(links)!=1:return None
        slug=company_key(urlsplit(url).path.rsplit('/',1)[-1].removesuffix('.html'))
        tokens={v for v in slug.split() if len(v)>2 and v not in {'company','member','directory','profile'}}
        choices=[]
        for h in headings:
            if not company_key(h) or re.search(r'\b(?:directory|find a|find your|members|search|contacts|welcome|results|about|cookie|privacy|our team|profile|listing)\b',h,re.I):continue
            common=tokens & set(company_key(h).split())
            if common and (len(common)>=2 or len(tokens)==1):choices.append((len(common),h))
        candidate=max(choices,default=(0,None))[1]
        if not candidate:return None
        matched=links[0];name=candidate
    data=parse_page(html,url)
    office={phone(v,'UK') for v in data.get('business_phones',[])}
    people=[]
    for pe in data.get('people',[]):
        if not pe.get('name') or not ROLE.search(pe.get('title','')):continue
        em=email(pe.get('email'));ph=phone(pe.get('work_phone'),'UK')
        if not em or host(em.split('@')[-1])!=host(matched) or shared_email(em):em=''
        if ph in office:ph=''
        if not em and ph and not (known_person and name_match(pe.get('name'),known_person.get('name'))):ph=''
        if not (em or ph) and not source.get('role_only'):continue
        people.append({'name':pe['name'],'title':pe['title'],'email':em,'work_phone':ph,'source':url})
    if known_person and known_person.get('name') and ROLE.search(known_person.get('title','')):
        name=known_person['name'];title=known_person['title'];domain=host(matched)
        first=norm(name).split()[0] if norm(name) else ''
        for tag in soup.select('h1,h2,h3,h4,h5,h6,strong,[class*="name"]'):
            if not name_match(tag.get_text(' ',strip=True),name):continue
            for card in list(tag.parents)[:4]:
                if card.name in ('body','main','html','header','footer'):break
                text=card.get_text(' ',strip=True)
                if len(text)>450:break
                # No emails from another company or another name; only a
                # mailbox tied to the known name/domain and one non-office
                # candidate number. The source title remains authoritative.
                raw=re.findall(r'[A-Za-z0-9.!#$%&*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',text)
                raw += [a.get('href','')[7:].split('?')[0] for a in card.select('a[href^="mailto:"]')]
                emails={email(x) for x in raw if email(x) and not shared_email(x) and host(email(x).split('@')[-1])==domain and first in email(x).split('@')[0]}
                nums=[a.get('href','')[4:].split('?')[0] for a in card.select('a[href^="tel:"]')]
                nums += re.findall(r'(?:\+44\s*(?:\(0\)\s*)?|0)7[\s().\d-]{8,16}\d|\b7\d{9}\b',text)
                phones={phone(v,'UK') for v in nums}-{''}-office
                if len(emails)!=1:continue
                phones={v for v in phones if len(v)==11 and v.startswith('07')}
                # Reject a number repeated in another person's card.
                ph=next(iter(phones)) if len(phones)==1 else ''
                if ph:
                    flat=re.sub(r'\D','',soup.get_text(' ',strip=True))
                    if flat.count(ph)>2:ph=''
                people.append({'name':name,'title':title,'email':next(iter(emails)),'work_phone':ph,'source':url})
                break
    # Contacts without attributable fields don't justify storing a raw company
    # under contact-first mode. Existing leads may still get identity evidence.
    return {'name':name,'website':matched,'source':url,'people':people}


def source_queries(profile,company='',person='',city=''):
    for source in profile.get('sources',[]):
        if not source.get('enabled') or not source.get('detail_path'):continue
        query=f'site:{host(source["url"])}{source["detail_path"]} '
        if company:query+='"'+company+'"'
        else:query+=profile['name']+' '+city+' director owner contact'
        if person:query+=' "'+person+'"'
        yield source,query


async def lookup_directory_contacts(lead,category,searcher,fetcher=None,max_pages=4,seed_url=None,verified_person=None):
    profile=get_profile(category); fetched=0; matches=[]; errors=[]
    fetcher=fetcher or fetch_public_source
    queries=list(source_queries(profile,lead.business_name,city=lead.city or ''))
    responses=await asyncio.gather(*(searcher(q,5) for _,q in queries),return_exceptions=True)
    seen=set()
    if seed_url:
        source=next((s for s in profile.get('sources',[]) if allowed_source(seed_url,s)),None)
        if source:
            seen.add(seed_url);fetched+=1
            try:
                page=await asyncio.wait_for(fetcher(seed_url,source),timeout=18)
                parsed=parse_directory_page(page['html'],page['url'],source,lead.business_name,lead.website,verified_person)
                if parsed:matches.append(parsed)
            except Exception as exc:errors.append({'source':source['label'],'error':type(exc).__name__})
    for (source,query),result in zip(queries,responses):
        if isinstance(result,Exception):errors.append({'source':source['label'],'error':type(result).__name__});continue
        for item in result.get('results',[]):
            url=item.get('url')
            if url in seen or not allowed_source(url,source) or fetched>=max_pages:continue
            if not company_match(lead.business_name,str(item.get('title',''))+' '+str(item.get('snippet',''))):continue
            seen.add(url);fetched+=1
            try:
                page=await asyncio.wait_for(fetcher(url,source),timeout=18)
                parsed=parse_directory_page(page['html'],page['url'],source,lead.business_name,lead.website,verified_person)
                if parsed:matches.append(parsed)
            except Exception as exc:errors.append({'source':source['label'],'error':type(exc).__name__})
    return {'status':'matched' if any(x['people'] for x in matches) else 'no_contact_evidence','pages_checked':fetched,'matches':matches,'errors':errors,'paid':False}


def apply_directory_contacts(lead,checks,result):
    """Fill gaps only when an exact current person or a complete alternate
    appears in a matched business-specific directory. Never use snippets."""
    ev=checks.setdefault('contact_evidence',{}); country=lead.country or 'UK'
    people=[p for m in result.get('matches',[]) for p in m.get('people',[])]
    office=phone(getattr(lead,'phone',None),country);business_mail=email(getattr(lead,'email',None))
    for pe in people:
        if phone(pe.get('work_phone'),country)==office:pe['work_phone']=''
        if email(pe.get('email'))==business_mail:pe['email']=''
    current=getattr(lead,'decision_maker_name',None)
    previous=max((pe for pe in people if name_match(pe['name'],current)),key=lambda pe:bool(pe.get('email'))+bool(pe.get('work_phone')),default=None)
    complete=next((pe for pe in people if pe.get('email') and pe.get('work_phone')),None)
    selected=previous or (complete if not current else None)
    if not selected and current and complete and not checks.get('manual_enrichment') and not all(ev.get(k) for k in ('decision_maker_email','decision_maker_phone')):
        selected=complete
        # A complete named alternate is allowed only when both work routes are
        # explicitly attached to that same card. Remove previous person's
        # contacts/evidence; never combine two people.
        for field in ('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone'):
            setattr(lead,field,None);ev.pop(field,None)
        lead.linkedin_profile=None
    if not selected and not current:selected=next(iter(people),None)
    if not selected:return []
    stamp=datetime.now(timezone.utc).isoformat();changed=[]
    for field,source_key in [('decision_maker_name','name'),('decision_maker_title','title'),('decision_maker_email','email'),('decision_maker_phone','work_phone')]:
        value=selected.get(source_key)
        if field.endswith('phone'):value=phone(value,country)
        if not value:continue
        existing=getattr(lead,field,None)
        if existing and ev.get(field):continue
        setattr(lead,field,value)
        ev[field]={'value':value,'source_url':selected['source'],'checked_at':stamp,'basis':'matched_public_directory_contact_card'}
        changed.append(field)
    return changed


async def discover_directory_candidates(category,city,searcher,fetcher=None,limit=30):
    profile=get_profile(category);fetcher=fetcher or fetch_public_source
    queries=list(source_queries(profile,city=city));matches=[];errors=[];seen=set();attempts=0;search_metrics={"returned":0,"off_target":0,"provider_errors":0}
    responses=await asyncio.gather(*(searcher(q,min(limit,25)) for _,q in queries),return_exceptions=True)
    for (source,_),result in zip(queries,responses):
        if isinstance(result,Exception):errors.append({'source':source['label'],'error':type(result).__name__});continue
        for err in result.get('errors',[]):
            errors.append({'source':source['label'],'provider':str(err.get('provider','')),'error':str(err.get('error',''))})
            search_metrics['provider_errors']+=1
        for item in result.get('results',[]):
            url=item.get('url');search_metrics['returned']+=1
            if len(matches)>=limit or attempts>=min(2*limit,40):break
            if not allowed_source(url,source):
                search_metrics['off_target']+=1;continue
            if url in seen:continue
            seen.add(url);attempts+=1
            try:
                page=await asyncio.wait_for(fetcher(url,source),timeout=18)
                rec=parse_directory_page(page['html'],page['url'],source)
                if rec and any(pe.get('email') or pe.get('work_phone') for pe in rec['people']) and host(rec['website']) not in {host(x['website']) for x in matches}:matches.append(rec)
            except Exception as exc:errors.append({'source':source['label'],'error':type(exc).__name__})
    return {'profile':profile['name'],'records':matches,'pages_checked':attempts,'errors':errors,'search_metrics':search_metrics,'paid':False}
