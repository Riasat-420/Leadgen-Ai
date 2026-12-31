"""V6 public professional contact adapters. No paid services, logins or private endpoints.
Source-specific parsers fail closed on ambiguous cards. Shared network identity is
never used as a duplicate key for explicitly independent estate agents.
"""
from __future__ import annotations
import asyncio, datetime as dt, json, re, string, time, unicodedata
from collections import Counter
from hashlib import sha256
from urllib.parse import urlsplit, urljoin, parse_qs
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree
from html import unescape
import httpx
from bs4 import BeautifulSoup
from research.qualification import (phone,email,shared_email,host,norm,ROLE,valid_source,
    company_key,assess,explicit_non_uk_address)
from research.research_cache import CACHE
from research.safeguards import permitted_url, fresh, suitable
from research.niche_profiles import get_profile
from scrapers.site_crawler import public_url

UA='LeadGen-AI public research/1.0'
SOURCES={
 'exp':('https://exp.uk.com/agents/','https://exp.uk.com/agents/results/'),
 'tle':('https://www.thelettingexperts.co.uk/agents',),
 'hortons':('https://hortons.co/agent/',),
 'avenue':('https://theavenue.co.uk/meet-the-partners',),
 'kw':('https://kwuk.com/sitemap.xml',),
 'nested':('https://nested.com/sitemap.xml','https://nested.com/partnerships'),
}
ROLE_SOURCE='https://join.exp.uk.com/'
SOCIAL={'linkedin.com','uk.linkedin.com','facebook.com','instagram.com'}
NETWORKS={'exp':'eXp UK','tle':'The Letting Experts','hortons':'Hortons','avenue':'The Avenue','kw':'Keller Williams UK','nested':'Nested'}
NATIONAL={'uk','united kingdom','gb','all uk','nationwide','national'}
def clean(v):return ' '.join(str(v or '').split())
def txt(tag):return tag.get_text(' ',strip=True) if tag else ''
def named(n):
    return bool(re.fullmatch(r"[A-Za-zÀ-ž][A-Za-zÀ-ž.'-]+(?: +[A-Za-zÀ-ž][A-Za-zÀ-ž.'-]+){1,4}",n)) and not re.search(r'\b(?:estates?|property|properties|agents?|team|group|sales|support|limited|ltd|realty|job|vacanc(?:y|ies)|retail park|shift)\b',n,re.I)
def canon_mail(v):
    m=email(v)
    if m.endswith('@expuk.com'):m=m.replace('@expuk.com','@exp.uk.com')
    return m
def named_mail(v,n):
    m=email(v)
    if not m or shared_email(m):return ''
    # A shared surname or substring does not establish attribution (e.g.
    # sue.wragg is not George Wragg). Match only published name formats.
    # Do not infer nicknames/aliases from proximity; ambiguous cards fail closed.
    local=re.sub(r'[^a-z0-9]','',m.split('@')[0])
    local=re.sub(r'\d+$','',local)
    tokens=[re.sub(r'[^a-z]','',word) for word in
            unicodedata.normalize('NFKD',str(n or '')).casefold().split()]
    tokens=[word for word in tokens if word]
    if len(tokens)<2:return ''
    first,last=tokens[0],tokens[-1]
    forms={first,first+last,last+first,first[0]+last,first+last[0],
           ''.join(tokens),first+''.join(word[0] for word in tokens[1:-1])+last}
    # Surname-only and initials-only routes are too ambiguous without
    # separately verified personal ownership.
    return m if local in forms and len(local)>2 else ''
def norm_person(v):return norm(v)
def hashed(kind,v):return sha256(f'{kind}:{v}'.encode()).hexdigest() if v else ''
def person_keys(name,dm_email,dm_phone):
    e=email(dm_email); p=phone(dm_phone,'UK')
    keys={hashed('email',e),hashed('email',canon_mail(e)),hashed('phone',p)}
    if canon_mail(e).endswith('@exp.uk.com'):keys.add(hashed('email',canon_mail(e).replace('@exp.uk.com','@expuk.com')))
    return keys-{''}
def existing_keys(row):
    # Existing company records can contain the named work route in either field.
    keys=person_keys(getattr(row,'decision_maker_name',''),getattr(row,'decision_maker_email',''),getattr(row,'decision_maker_phone',''))
    keys|=person_keys('',getattr(row,'email',''),getattr(row,'phone',''))
    return keys
def sources_for(category):
    p=get_profile(category)
    return [x for x in p.get('contact_adapters',[]) if x in SOURCES and permitted_url(SOURCES[x][0])] if p.get('enabled',True) else []
def social_links(container, exclude=()):
    out=[]
    for a in container.select('a[href]') if container else []:
        u=a['href']; h=host(u)
        if h not in SOCIAL or not valid_source(u) or u in exclude:continue
        path=urlsplit(u).path.lower().strip('/')
        if not path or path in {'expuk','exp.uk','kwuk','hortons','theavenue','thelettingexperts','sharer.php','share','login'}:continue
        if 'linkedin' in h and not path.startswith('in/'):continue
        if u not in out:out.append(u.split('?')[0])
    return sorted(out,key=lambda u:'linkedin' not in u)
def href_values(c,prefix):
    return [a['href'][len(prefix):].split('?')[0] for a in c.select('a[href]') if a['href'].lower().startswith(prefix)] if c else []
def distinct(vals,normalizer):
    return {normalizer(v) for v in vals}-{''}
def record(kind,name,loc,mail,mobile,source,excerpt,*,website='',role='',role_source='',socials=(),business_phone='',business_email='',query='',allow_direct=False):
    name=clean(name);loc=clean(loc);mail=named_mail(mail,name);mobile=phone(mobile,'UK')
    if not named(name) or not loc or loc.casefold() in NATIONAL or explicit_non_uk_address(loc) or not mail or not (re.match(r'^07[1-5789]',mobile) or (allow_direct and kind=='nested' and re.fullmatch(r'0[12]\d{9}',mobile))) or not role or not ROLE.search(role) or not valid_source(source):return None
    if not re.search(r'\bindependent\b|\bpartner\b|\bowner\b|\bself.employed\b',role,re.I):return None
    bp=phone(business_phone,'UK');be=email(business_email)
    return {'adapter':kind,'name':name,'location':loc,'decision_maker_name':name,'decision_maker_title':role,'decision_maker_email':mail,'decision_maker_phone':mobile,
            'business_name':name+' - '+NETWORKS[kind],'website':website if valid_source(website) else source,'business_phone':bp if bp!=mobile else '',
            'business_email':be if be!=mail else '', 'source':source,'role_source':role_source or source,'excerpt':clean(excerpt)[:700],'socials':list(socials),'query':query}
def parse_exp(html,url,query,role_verified):
    if not role_verified:return []
    s=BeautifulSoup(html,'lxml');out=[]
    for card in s.select('.single-agent'):
        name=txt(card.select_one('h3.name'));loc=txt(card.select_one('.place'))
        contacts=card.select_one('.agent-info')
        mails=distinct(href_values(contacts,'mailto:'),email)
        nums=distinct([txt(x).removeprefix('T:').strip() for x in contacts.select('li') if txt(x).startswith('T:')] if contacts else [],lambda v:phone(v,'UK'))
        if len(mails)!=1 or len(nums)!=1 or 'eXp agent since' not in txt(card):continue
        modal_link=card.select_one('[data-bs-target^="#mdlAgent-"]');website=''
        if modal_link:
            modal=s.find(id=modal_link['data-bs-target'][1:])
            for a in modal.select('a[href]') if modal else []:
                if 'microsite' in txt(a).lower() and valid_source(a['href']):website=a['href'];break
        r=record('exp',name,loc,next(iter(mails)),next(iter(nums)),url,txt(card),website=website,role='Self-employed estate agency business owner',role_source=ROLE_SOURCE,socials=social_links(card.select_one('.agent-social')),query=query)
        if r:out.append(r)
    return out
def parse_tle(html,url):
    s=BeautifulSoup(html,'lxml'); hero=s.select_one('.xhero'); article=s.select_one('article.tle-expert')
    if not hero or not article or 'runs an independent lettings business' not in txt(article).lower():return None
    name=txt(hero.select_one('#x-name'))
    match=re.search(r'Your Letting Expert\s*·\s*(.*?)\s+'+re.escape(name),txt(hero),re.I)
    mails=distinct(href_values(hero,'mailto:'),email);nums=distinct(href_values(hero,'tel:'),lambda v:phone(v,'UK'))
    if not match or len(mails)!=1 or len(nums)!=1:return None
    return record('tle',name,match.group(1),next(iter(mails)),next(iter(nums)),url,txt(hero),role='Independent lettings business owner',socials=social_links(article))
def parse_hortons(html,url):
    s=BeautifulSoup(html,'lxml');hero=s.select_one('.agent-hero__content');meta=s.select_one('.agent-hero__meta')
    if not hero or not meta:return None
    name=txt(hero.select_one('.agent-hero__name'))
    loc=re.search(r'LOCAL PARTNER\s+(.+?)\s+'+re.escape(name),txt(hero),re.I)
    mail=re.search(r'Email\s*([^\s]+@[^\s]+)',txt(meta),re.I);ph=re.search(r'Phone\s*(.*?)\s*Email',txt(meta),re.I)
    if not loc or not mail or not ph:return None
    return record('hortons',name,loc.group(1),mail.group(1),ph.group(1),url,txt(hero),role='Local estate agency partner',socials=list(dict.fromkeys(social_links(hero)+social_links(s.select_one('.agent-social-feed')))))
def parse_avenue(html,url):
    s=BeautifulSoup(html,'lxml')
    for img in s.select('img[src*="QRCode"]'):
        data=parse_qs(urlsplit(img['src']).query).get('data',[''])[0]
        if not data.startswith('BEGIN:VCARD'):continue
        lines={}
        for line in data.splitlines():
            if ':' in line:
                k,v=line.split(':',1);lines[k.upper()]=v.strip()
        name=lines.get('FN','');role=lines.get('TITLE','')
        if role.casefold()!='partner agent' or lines.get('URL','').rstrip('/')!=url.rstrip('/'):continue
        loc=next((x for x in s.stripped_strings if x.lower().startswith('covering ') and len(x)<160),'')
        if not loc:continue
        # vCard work line is separately labelled, not the network switchboard.
        return record('avenue',name,loc.removeprefix('Covering '),lines.get('EMAIL;WORK;INTERNET',''),lines.get('TEL;TYPE=CELL,VOICE',''),url, name+' | '+role+' | '+loc+' | published work vCard',role='Estate agency partner',business_phone=lines.get('TEL;TYPE=WORK,VOICE',''),socials=social_links(img.parent.parent))
    return None
def parse_kw(html,url):
    s=BeautifulSoup(html,'lxml')
    if not any(t.strip().casefold()=='independent business owner' for t in s.stripped_strings):return None
    h1=next((x for x in s.select('h1') if re.search(r'[\u2014-]\s*trusted estate agent in ',txt(x),re.I)),None)
    m=re.search(r'(.+?)\s*[\u2014-]\s*trusted estate agent in\s+(.+)',txt(h1),re.I)
    if not m:return None
    name,loc=m.groups(); candidate=None
    for a in s.select('a[href^="mailto:"]'):
        for par in list(a.parents)[:2]:
            if 'Sell your home with '+name in txt(par) and len(txt(par))<450:
                candidate=par;break
        if candidate:break
    if not candidate:return None
    mails=distinct(href_values(candidate,'mailto:'),email);nums=distinct(href_values(candidate,'tel:'),lambda v:phone(v,'UK'))
    if len(mails)!=1 or len(nums)!=1:return None
    site=next((a['href'] for a in candidate.select('a[href]') if 'visit my website' in txt(a).casefold() and valid_source(a['href']) and host(a['href']) not in {host(url),*SOCIAL}), '')
    return record('kw',name,loc,next(iter(mails)),next(iter(nums)),url,txt(candidate)+' | Independent Business Owner | '+txt(h1),website=site,role='Independent estate agency business owner',socials=social_links(candidate))
def parse_nested(html,url):
    """A local Nested profile explicitly pairs its contact and area-partner role."""
    if host(url)!='nested.com':return None
    s=BeautifulSoup(html,'lxml')
    for t in s.select('script,style,noscript'):t.decompose()
    text=s.get_text(' ',strip=True)
    if 'Get in touch' not in text or 'The modern estate agent' not in text:return None
    block=text.split('Get in touch',1)[1][:850]
    m=re.search(r"([a-z0-9._+-]+@nested\.com)\s*[—–|-]\s*((?:\+44\s*|0)[\d ()-]{9,16}\d)\s+([A-Z][A-Za-z’'-]+(?:\s[A-Z][a-zA-Z’'-]+){1,3})\s*[—–-]\s*(Area Partner|Partner Agent|Partner|Local Estate Agent|Personal Estate Agent|Local Partner|Director|Estate Agent|Area Director)\b",block,re.I)
    if not m:return None
    mail,number,name,title=m.groups()
    name=re.sub(r'^get started\s+', '', name, flags=re.I)
    if re.search(r'\b(?:get started|book now|contact us)\b',name,re.I):return None
    # Require individual independent partner evidence in page, not a network's central number.
    if not re.search(r'partner|director',title,re.I) and not re.search(r"run my own|not paid a base salary|100% of my pay|self-employed",text,re.I):return None
    if not re.search(r"own area|own business|partnered with Nested|not paid a base salary|100% of my pay|Area Partner|self-employed",text,re.I):return None
    head=s.find('h2');loc=txt(head) if head else ''
    if not loc:return None
    if re.search(r'jersey|guernsey|isle of man|dubai|spain|france|republic of ireland',loc,re.I):return None
    # Central network contacts are intentionally left blank.
    return record('nested',name,loc,mail,number,url,block[:400],website=url,
                  role='Self-employed '+title.title(),role_source=url,allow_direct=True)

PARSERS={'tle':parse_tle,'hortons':parse_hortons,'avenue':parse_avenue,'kw':parse_kw,'nested':parse_nested}

class PublicReader:
    def __init__(self):
        self.client=httpx.AsyncClient(follow_redirects=False,timeout=15,headers={'User-Agent':UA,'Accept':'text/html,application/xhtml+xml,application/xml,text/plain'})
        self.rules={};self.pages=Counter();self.errors=Counter()
    async def close(self):await self.client.aclose()
    async def read(self,url,*,method='GET',data=None):
        # Read only HTTPS on an explicitly configured official host. No redirects,
        # external login or inaccessible endpoints. Also enforce robots crawl delay.
        u=urlsplit(url);root=f'{u.scheme}://{u.netloc}'
        allowed={host(x) for v in SOURCES.values() for x in v}|{host(ROLE_SOURCE)}
        if u.scheme!='https' or u.username or u.password or host(url) not in allowed or not permitted_url(url):raise ValueError('unapproved source')
        await public_url(url)
        if root not in self.rules:
            await CACHE.rate_limit(root,1.5)
            r=await self.client.get(root+'/robots.txt')
            if r.status_code not in (200,404):raise ValueError('robots unavailable')
            rp=RobotFileParser();rp.parse(r.text[:200000].splitlines() if r.status_code==200 else [])
            self.rules[root]=rp
        rp=self.rules[root]
        if not rp.can_fetch(UA,url):raise ValueError('robots denied')
        delay=max(1.5,rp.crawl_delay(UA) or rp.crawl_delay('*') or 0)
        async def request():
            await CACHE.rate_limit(url,delay)
            async with self.client.stream(method,url,data=data) as r:
                r.raise_for_status()
                if r.is_redirect:raise ValueError('redirect not followed')
                content=bytearray()
                async for chunk in r.aiter_bytes():
                    content.extend(chunk)
                    if len(content)>2_000_000:raise ValueError('page too large')
                self.pages[host(url)]+=1
                return bytes(content).decode(r.encoding or 'utf8','replace')
        return await CACHE.get('v6-public',(url,method,json.dumps(data,sort_keys=True)),request,successful=lambda x:bool(x),ttl=900)

def profile_links(html,url,prefix):
    s=BeautifulSoup(html,'lxml');out=[]
    for a in s.select('a[href]'):
        v=urljoin(url,a['href']).split('#')[0].split('?')[0];p=urlsplit(v)
        if host(v)==host(url) and re.fullmatch(prefix+r'/?',p.path) and v not in out:out.append(v)
    return out

def profile_key(url):
    """Only a specific configured public profile, never a directory root."""
    if not permitted_url(url):return ''
    try:
        u=urlsplit(url);h=host(url);path=u.path.rstrip('/')
        patterns={'kwuk.com':r'/agent/[^/]+','hortons.co':r'/agent/(?!page/)[^/]+',
                  'thelettingexperts.co.uk':r'/agents/[^/]+','theavenue.co.uk':r'/agent-profile/[^/]+',
                  'nested.com':r'/[a-z0-9-]+'}
        if u.scheme!='https' or h not in patterns or u.query or u.fragment or not re.fullmatch(patterns[h],path):return ''
        return h+path
    except ValueError:return ''

def sitemap_locations(text):
    """Recover literal loc tags from a malformed public sitemap, not arbitrary URLs.
    Each consumer still validates origin and exact profile path; never follow a
    DTD/entity, cross-domain link, query URL, or redirect."""
    if re.search(r'<!DOCTYPE|<!ENTITY',text,re.I):raise ValueError('Sitemap DTD is not allowed')
    try:return [x.text for x in ElementTree.fromstring(text).iter() if x.tag.split('}')[-1]=='loc' and x.text]
    except ElementTree.ParseError:
        if re.search(r'<!DOCTYPE|<!ENTITY',text,re.I) or not re.search(r'<(?:urlset|sitemapindex)\b',text,re.I):raise
        return [unescape(x.strip()) for x in re.findall(r'<loc(?:\s[^>]*)?>\s*([^<>]{1,2048}?)\s*</loc>',text,re.I)]

async def collect(category,city,country,*,reader=None,progress=None,stop=None,enabled=None,known_keys=None,
                  known_profile_urls=None,recent_urls=None,on_record=None,on_scan=None,max_unknown_pages=250):

    """Collect bounded source snapshots, respecting source delay. Report failures.
    Geographic scoping is fail-closed: only nationwide UK or explicit city matches.
    """
    if str(country).casefold() not in NATIONAL|{'england','scotland','wales','northern ireland'}:
        return [],{'errors':{'non_uk':1},'pages':{},'raw':0}
    reader=reader or PublicReader()
    active=sources_for(category) if enabled is None else enabled;raw=[];source_counts=Counter();pre_skipped=Counter();known_keys=set(known_keys or ())
    known_profile_urls=set(known_profile_urls or ());recent_urls=set(recent_urls or ())
    scans=Counter();scanned_urls={};provisional=set();error_types=Counter()
    async def report(kind,stage):
        if on_scan:await on_scan(kind,stage,dict(scans),dict(source_counts),dict(error_types))
    def geo(rec):
        if city.casefold().strip() in NATIONAL and country.casefold().strip() in NATIONAL:return True
        # Do not assume locations are in requested home nation without evidence.
        return norm(city) in norm(rec['location']) if city.casefold().strip() not in NATIONAL|{'england','scotland','wales','northern ireland'} else norm(country) in norm(rec['location'])
    async def ready():return True if stop is None else await stop()
    async def add(kind,record):
        if record and geo(record):
            raw.append(record);source_counts[kind]+=1
            keys=person_keys(record['name'],record['decision_maker_email'],record['decision_maker_phone'])
            if keys & known_keys:
                pre_skipped[kind]+=1;scans['duplicate_contact:'+kind]+=1
            elif keys and not keys & provisional:
                provisional.update(keys);scans['new_candidate:'+kind]+=1
                # Provisional processing is in memory only. Global shared-route
                # collision checks below still run before anything is committed.
                if on_record:await on_record(record)
        else:scans['parser_or_geo_reject:'+kind]+=1
        if progress:await progress(kind,len(raw))
    async def source(kind):
        try:
            if not await ready():return
            base=SOURCES[kind][0]
            if kind=='exp':
                role=await reader.read(ROLE_SOURCE)
                role_verified='self employed estate agent' in BeautifulSoup(role,'lxml').get_text(' ',strip=True).lower()
                initial=await reader.read(base)
                form=BeautifulSoup(initial,'lxml').find('form',action='/agents/results/')
                if not form or form.get('method','').lower()!='post' or not role_verified:raise ValueError('public form or role evidence missing')
                for query in string.ascii_lowercase:
                    if not await ready():break
                    url=SOURCES[kind][1]
                    try:
                        page=await reader.read(url,method='POST',data={'action':'search','lat':'','lng':'','searchterm':query,'searchtype':'name'})
                        for rec in parse_exp(page,url,query,role_verified):await add(kind,rec)
                    except Exception:reader.errors[kind]+=1;break
                return
            page=await reader.read(base)
            scans['index_read:'+kind]+=1;await report(kind,'index')
            if kind=='nested':
                role_page=await reader.read(SOURCES[kind][1])
                if not re.search(r'self.employed|Nested Partner',BeautifulSoup(role_page,'lxml').get_text(' ',strip=True),re.I):return
                urls=[]
                for loc in sitemap_locations(page):
                    if not profile_key(loc) or host(loc)!=host(base):continue
                    path=urlsplit(loc).path
                    if not re.fullmatch(r'/[a-z0-9-]+',path):continue
                    if re.search(r'privacy|terms|cookie|contact|about|mortgage|calculator|partnership|inconversation|digital-doorknock|selling|letting|buying|career|invest|review|blog|valuation|home|offer|guide|register|help|press|company|region',path):continue
                    urls.append(loc)
            elif kind=='kw':
                urls=[loc for loc in sitemap_locations(page) if profile_key(loc) and host(loc)==host(base) and re.fullmatch(r'/agent/[^/]+/?',urlsplit(loc).path)]
            elif kind=='hortons':
                urls=profile_links(page,base,r'/agent/(?!page/)[^/]+')
                for p in range(2,5):
                    if not await ready():break
                    purl=urljoin(base,f'page/{p}/')
                    try:urls.extend(profile_links(await reader.read(purl),base,r'/agent/(?!page/)[^/]+'))
                    except Exception:reader.errors[kind]+=1
            elif kind=='tle':urls=profile_links(page,base,r'/agents/[^/]+')
            else:urls=profile_links(page,base,r'/agent-profile/[^/]+')
            failures=0;checked=0
            urls=list(dict.fromkeys(urls))[:250]
            scans['profile_links:'+kind]=len(urls);await report(kind,'links')
            for url in urls:
                if not await ready():break
                key=profile_key(url)
                if not key:continue
                if key in known_profile_urls:
                    scans['known_profile_skip:'+kind]+=1
                    if scans['known_profile_skip:'+kind]%10==0:await report(kind,'known_skip')
                    continue
                if key in recent_urls:
                    scans['recent_profile_skip:'+kind]+=1
                    if scans['recent_profile_skip:'+kind]%10==0:await report(kind,'recent_skip')
                    continue
                if checked>=max(1,min(250,int(max_unknown_pages))):
                    scans['page_budget_reached:'+kind]=1;break
                checked+=1
                try:
                    html=await asyncio.wait_for(reader.read(url),timeout=30)
                    rec=PARSERS[kind](html,url)
                    scans['profile_fetched:'+kind]+=1
                    await add(kind,rec);failures=0
                    # Successful reads only. Errors remain retryable next run.
                    scanned_urls[key]=dt.datetime.now(dt.timezone.utc).isoformat()
                except Exception as exc:
                    reader.errors[kind]+=1;error_types[kind+':'+type(exc).__name__]+=1;failures+=1
                    if failures>=3:break
                finally:await report(kind,'profile')
        except Exception as exc:
            reader.errors[kind]+=1;error_types[kind+':'+type(exc).__name__]+=1
        finally:await report(kind,'done')
    try:await asyncio.gather(*(source(k) for k in active if k in SOURCES and permitted_url(SOURCES[k][0])))
    finally:await reader.close()
    # Discard within-source/cross-source duplicates; conflicting shared contact
    # routes are not safe to attribute to more than one named person.
    people={}; routes=Counter()
    for r in raw:
        k=(norm_person(r['name']),canon_mail(r['decision_maker_email']),phone(r['decision_maker_phone'],'UK'))
        if k not in people or len(r['socials'])+bool(r['business_phone'])>len(people[k]['socials'])+bool(people[k]['business_phone']):people[k]=r
    for r in people.values():
        routes[phone(r['decision_maker_phone'],'UK')]+=1;routes[canon_mail(r['decision_maker_email'])]+=1
    distinct=[r for r in people.values() if routes[phone(r['decision_maker_phone'],'UK')]==1 and routes[canon_mail(r['decision_maker_email'])]==1]
    out=[r for r in distinct if not person_keys(r['name'],r['decision_maker_email'],r['decision_maker_phone']) & known_keys]
    return out,{'raw':len(raw),'distinct_people':len(distinct),'source_counts':dict(source_counts),'pages':dict(reader.pages),'errors':dict(reader.errors),'error_types':dict(error_types),'scan_metrics':dict(scans),'scanned_urls':scanned_urls,'shared_route_conflicts':len(people)-len(distinct),'pre_skipped_known_person':dict(pre_skipped),'paid':False}

def build_checks(rec,category,city,country):
    stamp=dt.datetime.now(dt.timezone.utc).isoformat()
    keys=('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone','business_phone','business_email')
    ev={k:{'value':rec[k],'source_url':rec['role_source'] if k=='decision_maker_title' else rec['source'],'checked_at':stamp,'basis':'official_independent_agent_card','excerpt':rec['excerpt'],'query':rec.get('query','')} for k in keys if rec.get(k)}
    return {'version':6,'source_adapter':rec['adapter'],'independent_contact':True,'source_record':{'location':rec['location'],'source':rec['source'],'role_source':rec['role_source'],'query':rec.get('query','')},
            'website':{'pages':1,'status':'completed','provider':'official_profile'},'fit':{'identity':True,'niche':True,'geography':True,'requested_category':category,'requested_city':city,'requested_country':country},
            'contact_evidence':ev,'social_profiles':{'status':'found' if rec['socials'] else 'no_results','urls':rec['socials']},
            'hiring_signals':{'status':'not_checked','results':[]},'run_metrics':{'revision':6,'paid':False},'paid_fallback':{'status':'disabled','budget_usd':0}}

def contact_assess(lead,checks):
    """Named decision-maker contact tier. Existing duplicates remain independently
    contact-complete, but are not fresh eligible. Strict tier remains v5 assess."""
    reasons=[];ev=checks.get('contact_evidence',{})
    p=get_profile(getattr(lead,'category',''))
    if p.get('enabled',True) is False:reasons.append('Disabled niche')
    for k in ('identity','niche','geography'):
        if not checks.get('fit',{}).get(k):reasons.append('Unverified '+k)
    for k,normalizer in [('decision_maker_name',norm),('decision_maker_title',norm),('decision_maker_email',email),('decision_maker_phone',lambda v:phone(v,getattr(lead,'country','UK') or 'UK'))]:
        item=ev.get(k,{})
        value=normalizer(getattr(lead,k,None))
        if not value or value!=normalizer(item.get('value')) or not valid_source(item.get('source_url')):reasons.append('Missing verified '+k)
        elif not evidence_fresh(item):reasons.append('Stale evidence for '+k)
    if not ROLE.search(str(getattr(lead,'decision_maker_title','') or '')):reasons.append('Not a decision-maker role')
    if shared_email(getattr(lead,'decision_maker_email','')):reasons.append('Shared inbox')
    # Also invalidate previously persisted source-adapter evidence whose
    # declared personal email doesn't match the person shown on the card.
    attribution_mismatch=bool(checks.get('independent_contact') and checks.get('source_adapter') in SOURCES and
                              not named_mail(getattr(lead,'decision_maker_email',''),getattr(lead,'decision_maker_name','')))
    if attribution_mismatch:reasons.append('Named email does not match decision-maker identity')
    dm=phone(getattr(lead,'decision_maker_phone',''),'UK')
    if not suitable(dm,ev.get('decision_maker_phone',{}).get('excerpt',''),direct=True) or dm==phone(getattr(lead,'phone',''),'UK'):
        reasons.append('Unsuitable or shared work phone')
    # Specific official source attests independently attributed local work dial.
    nested_direct=checks.get('source_adapter')=='nested' and checks.get('independent_contact') and host(ev.get('decision_maker_phone',{}).get('source_url'))=='nested.com' and bool(re.fullmatch(r'0[12]\d{9}',dm))
    if p.get('name')=='Real Estate' and not dm.startswith('07') and not nested_direct:reasons.append('No attributed mobile or verified approved-source direct dial')
    if checks.get('independent_contact') and not checks.get('source_adapter'):reasons.append('No approved independent source')
    if checks.get('duplicate'):reasons.append('Duplicate prospect')
    if checks.get('pipeline',{}).get('status')=='failed':reasons.append('Research failed')
    if checks.get('refresh',{}).get('status')=='needs_review':reasons.append('Original source could not be reconfirmed')
    return {'status':'contact_qualified' if not reasons else 'needs_review','version':6,'reasons':reasons or ['Named role, public work email and attributed work phone verified'],'full':not attribution_mismatch and assess(lead,checks)['status']=='qualified'}


async def refresh_contact_card(lead,prior,reader=None):
    """Re-read the same public card; never research or infer a new person.
    A failed or ambiguous refresh returns no new values and leaves history intact.
    """
    kind=prior.get('source_adapter');src=prior.get('source_record',{})
    if kind not in sources_for(lead.category) or not permitted_url(src.get('source')):return None
    reader=reader or PublicReader()
    try:
        if kind=='exp':
            query=src.get('query','')
            if not re.fullmatch(r'[A-Za-z]{1,40}(?: [A-Za-z\'-]{1,40}){0,3}',query):return None
            role=await reader.read(ROLE_SOURCE)
            role_ok='self employed estate agent' in BeautifulSoup(role,'lxml').get_text(' ',strip=True).lower()
            url=SOURCES[kind][1]
            page=await reader.read(url,method='POST',data={'action':'search','lat':'','lng':'','searchterm':query,'searchtype':'name'})
            candidates=parse_exp(page,url,query,role_ok)
        else:
            url=src['source'];candidate=PARSERS[kind](await reader.read(url),url);candidates=[candidate] if candidate else []
        matched=[r for r in candidates if norm_person(r['name'])==norm_person(lead.decision_maker_name)]
        if len(matched)!=1:return None
        r=matched[0]
        # For an identical common name, require a matching contact route or
        # an individually linked official profile URL (not directory index).
        same_mail=bool(canon_mail(r['decision_maker_email'])==canon_mail(lead.decision_maker_email))
        same_phone=bool(phone(r['decision_maker_phone'],'UK')==phone(lead.decision_maker_phone,'UK'))
        same_profile=r['website'].rstrip('/')==str(lead.website or '').rstrip('/') and r['website'].rstrip('/')!=r['source'].rstrip('/')
        if kind!='exp':same_profile=src['source'].rstrip('/')==r['source'].rstrip('/')
        if not (same_mail or same_phone or same_profile):return None
        requested_city=prior.get('fit',{}).get('requested_city','UK')
        requested_country=prior.get('fit',{}).get('requested_country','UK')
        if str(requested_city).casefold() not in NATIONAL and norm(requested_city) not in norm(r['location']):return None
        if str(requested_country).casefold() not in NATIONAL and norm(requested_country) not in norm(r['location']):return None
        return r
    except Exception:return None
    finally:await reader.close()

def evidence_fresh(item,days=30):
    try:
        return fresh(item.get('checked_at'),days)
    except (ValueError,TypeError):return False
