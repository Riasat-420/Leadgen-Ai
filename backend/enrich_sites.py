"""Public website identity matching only. Never infer permission to crawl for contacts."""
import asyncio
import argparse
import json
import re
import socket
from urllib.parse import urlsplit,urljoin
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
import httpx
from enrich_registry import inputs,SOURCE,OUT,observed,read_cache
from enrich_location import digest
from research.company_registry import company_numbers
from research.qualification import company_key,norm,host
from research.safeguards import permitted_url
from scrapers.site_crawler import public_url

BOT='LeadGenIdentity'
RESTRICTED=re.compile(r'\b(?:no (?:scraping|automated access)|(?:may not|must not|prohibit(?:ed)?|forbid(?:den)?|not permitted)[^.]{0,150}(?:scrap(?:e|ing)|robots?|spiders?|data mining|automated (?:access|means|tools))|personal (?:and |or )?non.commercial use only)\b',re.I)
PARKED=re.compile(r'\b(?:domain (?:name )?(?:is )?for sale|buy this domain|domain parking|domain has expired|access denied|verify you are human|just a moment\.\.\.)',re.I)
LOCATION=re.compile(r'\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b',re.I)
REGISTER=re.compile(r'\b(?:company (?:registration )?(?:no\.?|number)|registered (?:in (?:england(?: (?:&|and) wales)?|scotland|wales|northern ireland) )?(?:under )?(?:company )?(?:no\.?|number)|registration (?:number|no\.?))\s*[:#.-]?\s*([A-Z]{0,2}\d{6,8})\b',re.I)
CONFIRMED={'registration_and_name','legal_name_and_postcode'}


def domains(row):
    raw=re.sub(r'\s+(?:ltd|limited|plc|llp)\.?$','',row['Company Name'].lower()).strip()
    primary=re.sub('[^a-z0-9]','',raw)
    alternative=re.sub('[^a-z0-9]','',raw.replace('&','and'))
    if alternative==primary:
        alternative=re.sub('[^a-z0-9]','',re.sub(r'^(?:the )|(?:\s+\(?uk\)?)$','',raw))
    candidates=[]
    supplied=row.get('Company Website','').strip()
    if supplied and permitted_url(supplied) and supplied.startswith('https://'):
        candidates.append(host(supplied))
    if len(primary)>=4:
        candidates.extend(primary+tld for tld in ('.co.uk','.com','.uk'))
    if alternative!=primary and len(alternative)>=4:
        candidates.extend(alternative+tld for tld in ('.co.uk','.com'))
    return list(dict.fromkeys(d for d in candidates if re.fullmatch(r'[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})*\.[a-z]{2,12}',d)
                              and permitted_url('https://'+d)))


def alternatives(row):
    """One additional UK spelling and one company-suffix form, never a verified result alone."""
    raw=re.sub(r'\s+(?:ltd|limited|plc|llp)\.?$','',row['Company Name'].lower()).strip()
    words=re.findall('[a-z0-9]+',raw)
    compact=''.join(words)
    if len(compact)<4:return []
    names=[compact+'ltd']
    if 'and' in words:
        names.append(''.join(w for w in words if w!='and'))
    elif len(words)>1 and len(words[-1])>1 and words[-1] in ('group','services','solutions','holdings','consulting','consultancy'):
        names.append(''.join(words[:-1]))
    elif 2<=len(words)<=4:
        names.append('-'.join(words))
    elif 4<=len(compact)<=12:
        names.append(compact+'uk')
    return [d+'.co.uk' for d in dict.fromkeys(names) if 5<=len(d)<=63 and
            d+'.co.uk' not in domains(row) and permitted_url('https://'+d+'.co.uk')]


def identity(row,pages,postcode):
    n=row['Registration Number']
    key=company_key(row['Company Name'])
    legal=re.sub(r'\b(?:limited|ltd)\b','ltd',norm(row['Company Name']))
    ids=set(company_numbers(pages))
    name_seen=False
    exact_location=False
    for p in pages:
        text=p['text']
        text_norm=re.sub(r'\b(?:limited|ltd)\b','ltd',norm(text))
        ids.update(x.upper().zfill(8) if x.isdigit() else x.upper() for x in REGISTER.findall(text))
        name_seen |= len(key)>=4 and (' '+key+' ') in (' '+text_norm+' ')
        if (' '+legal+' ') in (' '+text_norm+' '):
            exact_location |= any(digest(n,value)==postcode for value in LOCATION.findall(text))
    if ids and ids!={n}:return 'conflicting_registration'
    if ids=={n} and name_seen:return 'registration_and_name'
    if exact_location and len(key)>=4:return 'legal_name_and_postcode'
    if ids=={n}:return 'number_only'
    if name_seen:return 'name_only'
    return 'no_identity_proof'


async def get(client,url,domain,limit):
    u=urlsplit(url)
    if u.scheme!='https' or host(url)!=domain or u.port not in (None,443) or u.username or u.password:
        raise ValueError('off_site')
    await public_url(url)
    async with client.stream('GET',url) as r:
        if r.is_redirect:return 'redirect',urljoin(url,r.headers.get('location',''))
        if r.status_code!=200:return str(r.status_code),''
        if not re.search(r'text/|application/xhtml',r.headers.get('content-type',''),re.I):return 'non_text',''
        buf=bytearray()
        async for chunk in r.aiter_bytes(32768):
            buf.extend(chunk)
            if len(buf)>limit:return 'oversize',''
        return '200',buf.decode('utf8','replace')


async def visit(client,domain,row,postcode):
    root='https://'+domain
    target=root+'/'
    pages=[]
    rules={}
    links=[]
    for _ in range(5):
        u=urlsplit(target)
        if u.scheme!='https' or host(target)!=domain or u.port not in (443,None) or u.username or u.password:
            return dict(domain=domain,status='off_site_redirect')
        origin='https://'+u.netloc
        if origin not in rules:
            code,body=await get(client,origin+'/robots.txt',domain,300000)
            if code=='redirect':
                new=urlsplit(body)
                if new.path=='/robots.txt' and new.netloc!=u.netloc and new.scheme=='https' and host(body)==domain and not pages:
                    target='https://'+new.netloc+'/'
                    continue
                return dict(domain=domain,status='robots_redirect')
            if code not in ('200','404') or (code=='200' and '<html' in body.lower()):
                return dict(domain=domain,status='robots_unavailable')
            rule=RobotFileParser()
            rule.parse(body.splitlines() if code=='200' else [])
            rules[origin]=rule
        rule=rules[origin]
        if not rule.can_fetch(BOT,target):return dict(domain=domain,status='robots_denied')
        await asyncio.sleep(max(2,rule.crawl_delay(BOT) or 0))
        code,body=await get(client,target,domain,1800000)
        if code=='redirect':
            target=body
            continue
        if code!='200':
            if pages and code=='404':break
            return dict(domain=domain,status='page_'+code)
        soup=BeautifulSoup(body,'lxml')
        for item in soup.select('script,style,noscript,svg'):item.decompose()
        text=' '.join(soup.stripped_strings)
        if PARKED.search(text[:700]):return dict(domain=domain,status='parked_or_blocked')
        if RESTRICTED.search(text):return dict(domain=domain,status='terms_hold')
        pages.append(dict(url=target,text=text))
        if len(pages)==1:
            for a in soup.select('a[href]'):
                link=urljoin(target,a['href']).split('#')[0]
                v=urlsplit(link)
                if host(link)!=domain or v.scheme!='https' or v.query or v.path in ('','/') or link==target:continue
                match=re.fullmatch(r'/(?:en/|pages/|policies/)?(terms(?:-and-conditions|-of-use|-of-service)?|legal(?:-notice)?|privacy(?:-policy)?|contact(?:-us)?)/?',v.path,re.I)
                if match:links.append((0 if match[1].lower().startswith(('terms','legal')) else 1,link))
            links=[v for _,v in sorted(set(links))][:2]
        if not links or len(pages)>=3 or (identity(row,pages,postcode) in CONFIRMED and not re.search('terms|legal',links[0],re.I)):break
        target=links.pop(0)
    if not pages:return dict(domain=domain,status='redirect_limit')
    return dict(domain=domain,status=identity(row,pages,postcode),sources=[p['url'] for p in pages])


async def run(rows,out,extra=False):
    out.mkdir(exist_ok=True,parents=True)
    pc=out/'location.json'
    postcodes=json.loads(pc.read_text()) if pc.exists() else {}
    path=out/('alternative_sites.jsonl' if extra else 'sites.jsonl')
    cache=read_cache(path)
    sem=asyncio.Semaphore(12)
    locks={}
    async with httpx.AsyncClient(timeout=6,follow_redirects=False,headers={'User-Agent':BOT+'/1.0 (UK company identity check)'}) as client:
        async def check(d,row):
            async with sem,locks.setdefault(d,asyncio.Lock()):
                try:
                    return await asyncio.wait_for(visit(client,d,row,postcodes.get(row['Registration Number'])),23)
                except socket.gaierror:return dict(domain=d,status='dns_unresolved')
                except (ValueError,httpx.HTTPError,TimeoutError,OSError,UnicodeError) as err:
                    return dict(domain=d,status=type(err).__name__)
        async def resolve(row):
            n=row['Registration Number']
            sites=alternatives(row) if extra else domains(row)
            old=cache.get(n,{})
            if old.get('name')==row['Company Name'] and old.get('domains')==sites:return
            candidates=await asyncio.gather(*(check(d,row) for d in sites))
            record=dict(id=n,name=row['Company Name'],domains=sites,at=observed(),results=candidates)
            f.write(json.dumps(record)+'\n')
            f.flush()
        with path.open('a',encoding='utf8') as f:
            for start in range(0,len(rows),100):
                await asyncio.gather(*(resolve(row) for row in rows[start:start+100]))
                print(min(len(rows),start+100),flush=True)


async def expand(rows,out,watch=False):
    import time
    deadline=time.monotonic()+1200
    while True:
        first=read_cache(out/'sites.jsonl')
        existing=read_cache(out/'alternative_sites.jsonl')
        todo=[]
        for row in rows:
            n=row['Registration Number']
            if n not in first or first[n]['name']!=row['Company Name']:continue
            if existing.get(n,{}).get('name')==row['Company Name']:continue
            if any(v['status'] in CONFIRMED for v in first[n]['results']):continue
            todo.append(row)
        if todo:await run(todo,out,True)
        if not watch or time.monotonic()>deadline or all(r['Registration Number'] in first for r in rows):return
        await asyncio.sleep(15)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=type(SOURCE),default=SOURCE)
    parser.add_argument('--out',type=type(OUT),default=OUT)
    parser.add_argument('--expand',action='store_true')
    args=parser.parse_args()
    if args.expand:asyncio.run(expand(inputs(args.input),args.out,watch=True))
    else:asyncio.run(run(inputs(args.input),args.out))
