"""V7 existing-lead enrichment. Fill verified gaps, never mutate saved identities or contact values.
New discovery deduplication remains separate. All providers here are free/public."""
from __future__ import annotations
import asyncio, json, re, time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin
from xml.etree import ElementTree as ET
import httpx
from bs4 import BeautifulSoup
from research.qualification import (assess, contact_evidence, company_match, name_match, norm, phone, email, shared_email, host, valid_source, ROLE, niche_match, geo_match, UK)
from research.contact_v6 import contact_assess, named_mail, named
from research.dashboard_quality import classify, parse_checks
from research.niche_profiles import get_profile
from research.directory_research import fetch_public_source, lookup_directory_contacts, _business_links
from research.research_cache import CACHE, cached_search
from research.company_registry import lookup_registry
from scrapers.site_crawler import parse_page, contact_link_priority
from scrapers.providers import duckduckgo_search, firecrawl_scrape, FIRECRAWL_LOCAL
from scrapers.estate_agents import clean_url
from research import evidence_ledger as ledger
from research.specialist_adapters import HEALTH,ESTATE,OTHER_DIRECTORY,professional_card,estate_refresh

FIELDS={'business_email':'email','business_phone':'phone','decision_maker_name':'decision_maker_name','decision_maker_title':'decision_maker_title','decision_maker_email':'decision_maker_email','decision_maker_phone':'decision_maker_phone'}
SAVED=tuple(FIELDS.values())+('website','linkedin_profile')
DIRECTORY_HOSTS={'thepracticerooms.co.uk','citytherapyrooms.co.uk','cardifftherapyrooms.co.uk','baytherapycentre.co.uk','re-vision.org.uk','psychologytoday.com','counselling-directory.org.uk','bacp.co.uk','exp.uk.com','expuk.com','thelettingexperts.co.uk','hortons.co','theavenue.co.uk','kwuk.com','propertymark.co.uk','ricsfirms.com','therequirementlist.com','cqc.org.uk','nhs.uk'}
DIRECTORY_HOSTS.update(HEALTH|set(ESTATE)|OTHER_DIRECTORY)
SOCIAL={'linkedin.com','uk.linkedin.com','facebook.com','instagram.com'}
BLOCKED_PURPOSE=re.compile(r'\b(?:emergency|urgent|crisis|safeguarding|complaints?|privacy officer|data protection|referral only|out of hours)\b',re.I)
THERAPY=re.compile(r'\b(?:psychotherap(?:y|ist)|counsell(?:ing|or)|clinical psychology|psychologist|therapy practice|therapist)\b',re.I)
SOLO=re.compile(r'\b(?:independent|self.employed|private practice|sole practitioner|own practice)\b',re.I)
SEARCH_HEALTH={}
def _g(lead,k):return str(getattr(lead,k,None) or '').strip()
def _stamp():return datetime.now(timezone.utc).isoformat()
def _normalized(field,v):
    if 'phone' in field:return phone(v,'UK')
    if 'email' in field:return email(v)
    return norm(v)
def missing(lead,checks=None):
    checks=checks if checks is not None else parse_checks(lead);ev=checks.get('contact_evidence',{})
    return [k for k,f in FIELDS.items() if not _g(lead,f) or not isinstance(ev.get(k),dict) or not valid_source(ev[k].get('source_url')) or not ledger.fresh(ev[k].get('checked_at')) or _normalized(k,ev[k].get('value'))!=_normalized(k,_g(lead,f))]
def identity(lead,text,profile=False):
    name=_g(lead,'decision_maker_name'); company=_g(lead,'business_name')
    return company_match(company,text) or company_match(company.split(' - ')[0],text) or bool(profile and named(name) and company_match(name,text))
def _source_profile(url):return host(url) in DIRECTORY_HOSTS and urlsplit(url).path.strip()!=''
def _same_value(k,a,b):return bool(_normalized(k,a) and _normalized(k,a)==_normalized(k,b))
def record(lead,checks,key,value,url,basis,excerpt=''):
    if not valid_source(url) or key not in FIELDS:return False
    value=phone(value,'UK') if 'phone' in key else email(value) if 'email' in key else str(value or '').strip()
    if not value:return False
    if key=='decision_maker_email' and (shared_email(value) or value==email(_g(lead,'email'))):return False
    if key=='decision_maker_phone' and (not re.fullmatch(r'0(?:[12]\d{9}|7[1-5789]\d{8})',value) or value==phone(_g(lead,'phone'),'UK')):return False
    if key=='business_email' and value==email(_g(lead,'decision_maker_email')):return False
    if key=='business_phone' and value==phone(_g(lead,'decision_maker_phone'),'UK'):return False
    f=FIELDS[key];old=_g(lead,f)
    if old and not _same_value(key,old,value):
        checks['conflicts'].append({'field':key,'candidate':value,'source_url':url,'reason':'existing value retained'})
        return False
    if not old:setattr(lead,f,value)
    checks['contact_evidence'][key]={'value':_g(lead,f),'source_url':url,'checked_at':_stamp(),'basis':basis,'excerpt':excerpt[:300]}
    return not old

async def bing_rss(query,limit):
    # Public RSS search results; no sign-in, proxy rotation or CAPTCHA bypass.
    async with httpx.AsyncClient(timeout=7,follow_redirects=False,headers={'User-Agent':'LeadGen-AI public research/1.0'}) as client:
        r=await client.get('https://www.bing.com/search',params={'q':query,'format':'rss'})
        r.raise_for_status()
        if len(r.content)>1_000_000:raise ValueError('Search response too large')
        root=ET.fromstring(r.content)
        return [{'title':x.findtext('title') or '', 'url':clean_url(x.findtext('link')), 'snippet':x.findtext('description') or ''} for x in root.findall('./channel/item')[:limit] if valid_source(clean_url(x.findtext('link')))]

async def free_search(query,limit=5):
    errors=[]
    for provider,fn,site in [('duckduckgo',duckduckgo_search,'https://html.duckduckgo.com'),('bing_rss',bing_rss,'https://www.bing.com')]:
        if SEARCH_HEALTH.get(provider,0)>time.monotonic():
            errors.append({'provider':provider,'error':'cooldown'});continue
        try:
            await CACHE.rate_limit(site,interval=1.1)
            results=await asyncio.wait_for(fn(query,limit),timeout=9)
            if results:return {'provider':provider,'results':results,'errors':errors}
            errors.append({'provider':provider,'error':'no_results'})
        except Exception as exc:
            SEARCH_HEALTH[provider]=time.monotonic()+45
            errors.append({'provider':provider,'error':type(exc).__name__})
    return {'provider':None,'results':[],'errors':errors}

async def read_page(url):
    # Reuse the robots-aware HTTP reader, bounded to the public destination.
    p=urlsplit(url)
    if p.scheme!='https':url='https://'+p.netloc+p.path+('?' + p.query if p.query else '');p=urlsplit(url)
    if not p.path:url=url.rstrip('/')+'/'
    src={'url':url,'enabled':True,'detail_path':'/'}
    data=await asyncio.wait_for(fetch_public_source(url,src),timeout=16)
    parsed=parse_page(data['html'],data['url'])
    parsed['url']=data['url'];parsed['html']=data['html']
    # Firecrawl is local only, and runs only after public access was confirmed.
    if FIRECRAWL_LOCAL and len(parsed.get('text',''))<160:
        try:
            fc=await asyncio.wait_for(firecrawl_scrape(data['url'],max_pages=1,request_timeout=5),timeout=8)
            if fc.get('html'):
                better=parse_page(fc['html'],data['url'])
                if len(better.get('text',''))>len(parsed.get('text','')):
                    parsed={**better,'url':data['url'],'html':fc['html']}
        except Exception:pass
    return parsed

def _page_text(p):return ' '.join(str(p.get(k) or '') for k in ('title','description','text'))
def _apply_page(lead,checks,p,official=False):
    url=p['url'];text=_page_text(p);profile=host(url) in DIRECTORY_HOSTS
    if not identity(lead,text,profile):return False
    checks['fit']['identity']=True
    requested=checks.get('fit',{}).get('requested_category') or lead.category
    checks['fit']['niche']|=bool(niche_match(requested,text,requested) or get_profile(requested)['name']=='Healthcare' and THERAPY.search(text))
    checks['fit']['geography']|=geo_match(lead.country or 'UK',lead.city or 'UK',lead.address,text)
    current=_g(lead,'decision_maker_name')
    people=[v for v in p.get('people',[]) if named(str(v.get('name') or '')) and ROLE.search(str(v.get('title') or ''))]
    if not current and official and len({norm(v['name']) for v in people})==1:
        record(lead,checks,'decision_maker_name',people[0]['name'],url,'official_named_contact_card')
        current=_g(lead,'decision_maker_name')
    for pe in people:
        if not name_match(pe.get('name'),current):continue
        for k,v in [('decision_maker_name',pe.get('name')),('decision_maker_title',pe.get('title')),('decision_maker_email',pe.get('email')),('decision_maker_phone',pe.get('work_phone'))]:
            record(lead,checks,k,v,url,'matched_named_contact_card',str(pe.get('evidence_excerpt') or ''))
    # A single named profile card can establish exact existing direct routes,
    # even when the general parser fails to recognise a specialist's title.
    # Do not use a directory's footer, central reception or unrelated people.
    specific=professional_card(p,lead) if profile else None
    if specific:
        for key,v in (('decision_maker_name',current),('decision_maker_email',specific['email']),('decision_maker_phone',specific['phone'])):
            record(lead,checks,key,v,url,'specialist_named_professional_card',specific['excerpt'])
        checks.setdefault('specialist_matches',[]).append({'source':url,'adapter':host(url)})
    if profile and current:
        soup=BeautifulSoup(p.get('html',''),'lxml')
        headings=soup.select('h1,h2')
        card=None
        for h in headings:
            if not name_match(h.get_text(' ',strip=True),current):continue
            for parent in list(h.parents)[:5]:
                if parent.name in ('body','html','header','footer'):break
                txt=parent.get_text(' ',strip=True)
                if len(txt)>4500:break
                if parent.select_one('a[href^="mailto:"]') or parent.select_one('a[href^="tel:"]'):
                    card=parent;break
            if card:break
        if card:
            txt=card.get_text(' ',strip=True)
            if not BLOCKED_PURPOSE.search(txt):
                record(lead,checks,'decision_maker_name',current,url,'matched_single_person_profile')
                title=_g(lead,'decision_maker_title')
                if title and ROLE.search(title) and company_match(title,txt):
                    record(lead,checks,'decision_maker_title',title,url,'matched_single_person_profile')
                mails={email(a['href'][7:].split('?')[0]) for a in card.select('a[href^="mailto:"]')}
                mails={v for v in mails if named_mail(v,current) and not shared_email(v)}
                nums={phone(a['href'][4:].split('?')[0],'UK') for a in card.select('a[href^="tel:"]')}-{''}
                if len(mails)==1:
                    record(lead,checks,'decision_maker_email',next(iter(mails)),url,'matched_single_person_profile')
                # Exact saved direct number can be reconfirmed; a new phone
                # requires a named card with one email and one direct number.
                if len(nums)==1 and (len(mails)==1 or phone(_g(lead,'decision_maker_phone'),'UK') in nums):
                    v=next(iter(nums))
                    # Card must not repeat the host's generic office number.
                    if v not in {phone(x,'UK') for x in p.get('business_phones',[])} or v==phone(_g(lead,'decision_maker_phone'),'UK') and len(mails)==1:
                        record(lead,checks,'decision_maker_phone',v,url,'matched_single_person_profile')
    if official and not profile:
        # Only page-level explicitly classified business routes on the company
        # site, never the directory operator's office or a restricted-purpose number.
        if not BLOCKED_PURPOSE.search(text[:1200]):
            for key,values,normalizer in [('business_email',p.get('business_emails',[]),email),('business_phone',p.get('business_phones',[]),lambda v:phone(v,'UK'))]:
                vs={normalizer(v) for v in values}-{''}
                if key=='business_email':vs={v for v in vs if shared_email(v) and host(v.split('@')[-1])==host(url)}
                else:vs={v for v in vs if v.startswith(('01','02','03'))}
                field=FIELDS[key]
                if _g(lead,field):vs={v for v in vs if _same_value(key,v,_g(lead,field))}
                if len(vs)==1:record(lead,checks,key,next(iter(vs)),url,'official_business_contact_page')
    if not _g(lead,'linkedin_profile') and current:
        for u in p.get('socials',[]):
            if host(u) in SOCIAL and valid_source(u) and company_match(current,u.replace('-',' ')) and ('linkedin' not in host(u) or '/in/' in u):
                lead.linkedin_profile=u
                checks['social_profiles']={'status':'found','urls':[u],'source_url':url,'basis':'named_link_on_matched_page'}
                break
    return True

def select_queries(lead,checks):
    person=_g(lead,'decision_maker_name');company=_g(lead,'business_name').split(' - ')[0];place=_g(lead,'city')
    if place in ('UK','United Kingdom'):place=''
    domain=host(_g(lead,'website'));q=[]
    # Each query has an actual unresolved field, not another generic check.
    missing_keys=set(missing(lead,checks))
    if missing_keys&{'decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone'}:
        q.append(f'"{person or company}" "{company}" {place} professional contact email telephone' if person and norm(person)!=norm(company) else f'"{person or company}" {place} {lead.category or ""} owner contact email telephone')
    if missing_keys&{'business_email','business_phone'} or not domain:
        q.append(f'"{company}" {place} {lead.category or ""} official website contact email telephone')
    if not _g(lead,'linkedin_profile') and person:q.append(f'"{person}" {place} {lead.category or ""} LinkedIn')
    return list(dict.fromkeys(q))[:3]

async def enrich(lead,db,*,reader=read_page,searcher=free_search,target=None):
    started=time.monotonic();prior=parse_checks(lead);before={k:_g(lead,k) for k in SAVED}
    requested=(target or {}).get('category') or prior.get('fit',{}).get('requested_category') or lead.category
    old_tier=classify(lead)['tier'];old_verified=set(k for k in FIELDS if k not in missing(lead,prior))
    checks={'version':7,'existing_qualification_revision':71,'existing_qualification_checked':True,
      'contact_evidence':{k:v for k,v in prior.get('contact_evidence',{}).items() if k in old_verified},
      'conflicts':[],'fit':{'identity':False,'niche':False,'geography':False,'requested_category':requested,'requested_city':lead.city or 'UK','requested_country':lead.country or 'UK'},
      'website':{'pages':0,'status':'no_website'},'search':[],'page_errors':[],'social_profiles':prior.get('social_profiles',{}),
      'hiring_signals':prior.get('hiring_signals',{}),'new_export_eligible':False}
    # Preserve earlier verified evidence and fit only when the saved identity has
    # not changed and was actually source-backed.
    if old_verified and all(prior.get('fit',{}).get(k) for k in ('identity','niche','geography')):
        for k in ('identity','niche','geography'):checks['fit'][k]=True
        if get_profile(prior.get('fit',{}).get('requested_category') or lead.category)['name']!=get_profile(requested)['name']:checks['fit']['niche']=False
        checks['website']=prior.get('website',checks['website'])
        for key in ('source_adapter','source_record','independent_contact'):
            if prior.get(key):checks[key]=prior[key]
    evidence_rows=ledger.saved(db,lead)
    reused=ledger.reuse(db,lead,checks,evidence_rows)
    checks['evidence_ledger']={'reused_fields':reused,'available_sources':len(ledger.seed_urls(evidence_rows))}
    verified_before_live=set(FIELDS)-set(missing(lead,checks))
    visited=set();pages=[];current_url=_g(lead,'website');official_host=host(current_url) if host(current_url) not in DIRECTORY_HOSTS else ''
    async def read(u,official=False,candidate=False):
        if not valid_source(u) or u in visited or len(visited)>=5:return None
        visited.add(u)
        try:
            p=await reader(u)
            if host(p['url'])!=host(u):return None
            if candidate:
                text=_page_text(p)
                # A candidate from search or linked microsite must establish
                # its identity and UK niche independently, not borrow fit
                # evidence from a different page.
                niche_ok=niche_match(requested,text,requested) or (get_profile(requested)['name']=='Healthcare' and THERAPY.search(text))
                if not identity(lead,text,True) or not niche_ok or not geo_match(lead.country or 'UK',lead.city or 'UK',lead.address,text):return None
            if _apply_page(lead,checks,p,official):
                pages.append(p);return p
        except Exception as exc:checks['page_errors'].append({'url':u,'error':type(exc).__name__})
        return None
    if any(k.startswith('decision_maker_') for k in missing(lead,checks)) and get_profile(lead.category)['name']=='Real Estate' and evidence_rows:
        try:
            result=await asyncio.wait_for(estate_refresh(lead,evidence_rows),timeout=20)
            if result:
                kind,rec=result
                for key in ('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone','business_email','business_phone'):
                    rv=rec.get('name') if key=='decision_maker_name' else rec.get(key)
                    record(lead,checks,key,rv,rec.get('role_source') if key=='decision_maker_title' else rec.get('source'),'specialist_estate_contact_card',rec.get('excerpt',''))
                checks['specialist_matches']=[{'adapter':kind,'source':rec.get('source')}]
                for k in ('identity','niche','geography'):checks['fit'][k]=True
        except Exception as e:checks['specialist_error']=type(e).__name__
    if missing(lead,checks):
        seeds=ledger.seed_urls(evidence_rows)
        for u in sorted(seeds,key=lambda u:host(u) in DIRECTORY_HOSTS)[:2]:
            if u==current_url:continue
            if host(u) in DIRECTORY_HOSTS:
                if any(k.startswith('decision_maker_') for k in missing(lead,checks)):await read(u,False)
            else:
                candidate=await read(u,True,candidate=True)
                if candidate:official_host=host(u);checks['practice_website']={'url':u,'source':u}
    if current_url and valid_source(current_url) and missing(lead,checks):
        base=await read(current_url,bool(official_host))
        if base and official_host and missing(lead,checks):
            links=sorted({u for u in base.get('links',[]) if host(u)==official_host and u!=current_url},key=contact_link_priority)
            for u in links[:2]:await read(u,True)
        if base and _source_profile(current_url):
            # A professional's explicitly linked independent site is a valid
            # candidate only if it independently matches the known identity.
            links=_business_links(BeautifulSoup(base.get('html',''),'lxml'),current_url)
            if len(links)==1 and host(links[0]) not in DIRECTORY_HOSTS:
                p=await read(links[0],True,candidate=True)
                if p:official_host=host(links[0]);checks['practice_website']={'url':links[0],'source':current_url}
    async def query(q):
        try:return await cached_search(searcher,q,5)
        except Exception as e:return {'results':[],'errors':[{'error':type(e).__name__}]}
    queries=select_queries(lead,checks)
    for q,result in zip(queries,await asyncio.gather(*(query(q) for q in queries))):
        checks['search'].append({'query':q,'provider':result.get('provider'),'results':len(result.get('results',[])),'errors':result.get('errors',[])})
        for item in result.get('results',[]):
            u=item.get('url','');txt=str(item.get('title',''))+' '+str(item.get('snippet',''))
            if not valid_source(u) or not identity(lead,txt,True):continue
            if host(u) in SOCIAL:
                if not _g(lead,'linkedin_profile') and '/in/' in u and 'linkedin' in host(u) and company_match(_g(lead,'decision_maker_name'),item.get('title','')) and company_match(_g(lead,'business_name').split(' - ')[0],txt) and (norm(_g(lead,'business_name').split(' - ')[0])!=norm(_g(lead,'decision_maker_name')) or niche_match(lead.category,txt)):
                    lead.linkedin_profile=u;checks['social_profiles']={'status':'found','urls':[u],'basis':'matched_professional_public_search','source_url':u}
                continue
            if host(u)==official_host or _source_profile(u):
                await read(u,host(u)==official_host)
            elif not official_host and not _source_profile(u) and host(u) not in DIRECTORY_HOSTS:
                # Search can find the independent practice behind a public
                # directory card. Verify it separately, preserve the original
                # website field if populated, and record the alternate website.
                if company_match(_g(lead,'business_name').split(' - ')[0],txt):
                    p=await read(u,True,candidate=True)
                    if p:
                        if not current_url:lead.website=u
                        else:checks['practice_website']={'url':u,'source':u}
                        official_host=host(u)
            if len(visited)>=5:break
    if not _g(lead,'decision_maker_name') and pages and official_host:
        try:
            reg=await asyncio.wait_for(lookup_registry(lead,[p for p in pages if host(p['url'])==official_host]),timeout=18)
            checks['company_registry']={'status':reg.get('status')}
            if reg.get('status')=='matched' and len(reg.get('people',[]))==1:
                pe=reg['people'][0]
                for k,f in [('decision_maker_name','name'),('decision_maker_title','title')]:record(lead,checks,k,pe.get(f),reg['source_url'],'companies_house_active_officer')
        except Exception as e:checks['company_registry']={'status':'unavailable','error':type(e).__name__}
    # Niche-specific directory lookup even when named fields exist but lack
    # evidence; only independently matched exact identity/website contact cards.
    if official_host and any(k.startswith('decision_maker_') for k in missing(lead,checks)) and get_profile(requested).get('sources') and not all(x.get('errors') and not x.get('results') for x in checks['search']):
        try:
            verified={'name':_g(lead,'decision_maker_name'),'title':_g(lead,'decision_maker_title')} if all(k in checks['contact_evidence'] for k in ('decision_maker_name','decision_maker_title')) else None
            d=await asyncio.wait_for(lookup_directory_contacts(lead,requested,query_adapter(searcher),max_pages=2,verified_person=verified),timeout=24)
            checks['directory_research']={'status':d['status'],'pages_checked':d['pages_checked'],'errors':d['errors']}
            for m in d['matches']:
                for pe in m['people']:
                    if not name_match(pe.get('name'),_g(lead,'decision_maker_name')):continue
                    for k,v in [('decision_maker_name',pe.get('name')),('decision_maker_title',pe.get('title')),('decision_maker_email',pe.get('email')),('decision_maker_phone',pe.get('work_phone'))]:
                        record(lead,checks,k,v,pe['source'],'matched_public_directory_card')
        except Exception as e:checks['directory_research']={'status':'unavailable','error':type(e).__name__}
    checks['website']={**checks['website'],'pages':max(len(pages),checks['website'].get('pages',0)),'live_pages':len(pages),'status':'completed' if pages else checks['website'].get('status','unavailable'),'provider':'v7_public_pages' if pages else checks['website'].get('provider','evidence_ledger')}
    # Do not introduce another person's already saved direct route.
    from database import Lead
    for key in ('decision_maker_email','decision_maker_phone'):
        f=FIELDS[key]
        if not before[f] and _g(lead,f) and getattr(lead,'id',None):
            col=getattr(Lead,f)
            with db.no_autoflush:
                duplicates=db.query(Lead.id,Lead.decision_maker_name).filter(Lead.id!=lead.id,col==_g(lead,f)).all()
            if any(not name_match(name,_g(lead,'decision_maker_name')) for _,name in duplicates):
                checks['conflicts'].append({'field':key,'candidate':_g(lead,f),'reason':'route already attributed to another saved contact'})
                setattr(lead,f,None);checks['contact_evidence'].pop(key,None)
    # Existing data's qualification is independent of fresh-discovery exclusions.
    # Never promote it into new-lead exports.
    full=assess(lead,checks);contact=contact_assess(lead,checks)
    checks['qualification']=full;checks['contact_quality']=full;checks['contact_quality_v6']=contact
    lead.qualification_status='qualified' if full['status']=='qualified' else contact['status']
    lead.qualification_reason='; '.join(full['reasons'] if lead.qualification_status=='qualified' else contact['reasons'])
    lead.research_status='completed';lead.research_completed_at=datetime.utcnow()
    changes=[{'field':k,'before':before[k],'after':_g(lead,k)} for k in SAVED if not before[k] and _g(lead,k)]
    assert all(not before[k] or _g(lead,k)==before[k] for k in SAVED)
    new_verified=set(checks['contact_evidence'])-old_verified
    checks['field_changes']=changes;checks['field_history']=(prior.get('field_history',[])+changes)[-100:]
    retry=bool(checks['page_errors'] or any(x['errors'] and not x['results'] for x in checks['search'])) and lead.qualification_status!='qualified'
    checks['retryable_provider_failure']=retry
    # Keep historical agency audit available, but revalidate against current fit/evidence.
    for key in ('agency_quality','retained_agency_quality','manual_audit_20261231','suppressed','do_not_call'):
        if key in prior:checks[key]=prior[key]
    checks['run_metrics']={'revision':71,'elapsed_seconds':round(time.monotonic()-started,2),'paid':False,'fields_added':[x['field'] for x in changes],'new_verified_fields':sorted(new_verified),'before_tier':old_tier,'after_tier':classify(lead,checks)['tier']}
    try:src=json.loads(lead.research_sources or '[]')
    except Exception:src=[]
    lead.research_sources=json.dumps(list(dict.fromkeys([*src,*[x['source_url'] for x in checks['contact_evidence'].values()],*[p['url'] for p in pages]])),ensure_ascii=False)
    checks['evidence_ledger']['persisted_live_evidence']=ledger.save_live(db,lead,checks)
    checks['run_metrics']['reused_evidence_fields']=len(reused)
    checks['run_metrics']['new_live_verified_fields']=sorted(set(checks['contact_evidence'])-verified_before_live)
    lead.research_checks=json.dumps(checks,ensure_ascii=False)
    db.commit()
    return {'outcome':'qualified' if lead.qualification_status=='qualified' else 'contact_qualified' if lead.qualification_status=='contact_qualified' else 'review','fields_added':checks['run_metrics']['fields_added'],'verified':len(set(checks['contact_evidence'])-verified_before_live),'reused':len(reused),'retryable':retry,'before_tier':old_tier,'after_tier':checks['run_metrics']['after_tier']}

def query_adapter(searcher):
    async def call(q,n):return await cached_search(searcher,q,n)
    return call

def prioritized(lead):
    checks=parse_checks(lead)
    # Prefer records close to a useful named contact, then previous failed runs.
    gaps=sum(not _g(lead,f) for f in ('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone'))
    return (gaps,not bool(_g(lead,'website')),sum(not _g(lead,f) for f in ('email','phone')),not bool(checks.get('retryable_provider_failure')),-lead.id)
