"""Free, bounded UK company-registry role verification.

Only the public Companies House website is queried. An official website
registration number or an exact legal-name and locality match is required.
No addresses, dates of birth or personal contact data are retained.
"""
import asyncio
import re
from urllib.parse import quote, urljoin
from urllib.robotparser import RobotFileParser
import httpx
from bs4 import BeautifulSoup
from research.qualification import company_key, company_match, norm, UK, name_match, email, shared_email, host, valid_source

BASE='https://find-and-update.company-information.service.gov.uk'
NUMBER=r'(?:[0-9]{8}|(?:SC|NI|OC|SO|NC|LP|SL|NL)[0-9]{6})'
REG_NUMBER=re.compile(r'\b(?:registered\s+(?:company\s+)?(?:number|no\.?)|(?:company\s+)(?:registration\s+)?(?:number|no\.?|#)|registration\s+(?:number|no\.?))\s*[:#;\.\-]?\s*('+NUMBER+r')\b',re.I)
ROLE_TYPES={'director':'Director','llp member':'Partner','llp designated member':'Partner'}
POSTCODE=re.compile(r'\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b',re.I)
BAD_LINK=re.compile(r'\b(?:retired|resigned|dissolved|liquidation|administration)\b',re.I)

def company_numbers(pages):
    """Only exact registration labels and public official register links."""
    found=set()
    for pg in pages or []:
        for n in REG_NUMBER.findall(str(pg.get('text',''))):found.add(n.upper())
        for n in pg.get('company_numbers',[]):
            if re.fullmatch(NUMBER,str(n),re.I):found.add(str(n).upper())
    return sorted(found)

def official_address_postcode(lead,pages):
    """Exact location from one labelled first-party business address; never infer a city."""
    domain=host(getattr(lead,'website',''))
    if not domain:return ''
    labels=re.compile(r'\b(?:registered office|registered address|physical address|business address|company address|head office|contact address)\b',re.I)
    codes=set()
    for page in pages:
        url=page.get('url','')
        if host(url)!=domain or not valid_source(url) or not url.startswith('https://'):continue
        text=str(page.get('text',''))
        for m in labels.finditer(text):
            after=text[m.end():m.end()+165]
            found={re.sub(r'\s','',x).upper() for x in POSTCODE.findall(after)}
            if len(found)==1:codes.update(found)
            elif len(found)>1:return ''
    return next(iter(codes)) if len(codes)==1 else ''


def local_match(lead,text,official_postcode=''):
    if official_postcode:
        # On nationwide discovery the official business address is matching
        # evidence, not a new address written to the lead.
        return official_postcode in {re.sub(r'\s','',x).upper() for x in POSTCODE.findall(str(text or ''))}

    text=str(text or '')
    for p in POSTCODE.findall(str(getattr(lead,'address','') or '')):
        if re.sub(r'\s','',p).casefold() in re.sub(r'\s','',text).casefold():return True
        area=p.split()[0]
        if len(area)>=2 and re.search(r'\b'+re.escape(area)+r'\b',text,re.I):return True
    city=str(getattr(lead,'city','') or '').strip()
    return bool(city and city.lower() not in UK|{'nationwide','remote','global','unknown'} and company_match(city,text))

def parse_officers(content):
    soup=BeautifulSoup(content,'lxml')
    out=[]
    for node in soup.select('.appointment, div[class^="appointment-"]'):
        text=' '.join(node.stripped_strings)
        match=re.search(r'\bRole\s+Active\s+(Director|LLP Member|LLP Designated Member)\b',text,re.I)
        if not match:continue
        a=node.select_one('a[href*="/appointments"]')
        if not a:continue
        name=' '.join(a.stripped_strings).strip()
        if ',' in name:
            last,first=name.split(',',1);name=first.strip()+' '+last.strip().title()
        if len(name.split())<2 or re.search(r'\b(?:LIMITED|LTD|LLP|SECRETARIES|SERVICES|NOMINEES)\b',name,re.I):continue
        out.append({'name':name,'title':ROLE_TYPES[match.group(1).lower()]})
    return out

def exact_named_mail(person, emails, domain):
    """An already-published full-name mailbox, not a guessed address."""
    parts=re.findall(r'[a-z]+',str(person).lower())
    if len(parts)<2 or len(parts[0])<2 or len(parts[-1])<2:return ''
    first,last=parts[0],parts[-1]
    exact={first+last,''.join(parts)}
    matched=[]
    for value in emails:
        e=email(value)
        if not e or shared_email(e):continue
        local,host=e.split('@',1)
        if host!=domain:continue
        if re.sub(r'[^a-z]','',local) in exact:matched.append(e)
    matches=list(dict.fromkeys(matched))
    return matches[0] if len(matches)==1 else ''

async def lookup_registry(lead, pages, fetch=None):
    country=str(getattr(lead,'country','') or '').lower().strip()
    if country not in UK or not pages:return {'status':'not_applicable','people':[]}
    company=getattr(lead,'business_name','') or ''
    if not company:return {'status':'no_company','people':[]}
    numbers=company_numbers(pages)
    postcode=official_address_postcode(lead,pages)
    text=' '.join(str(p.get('title',''))+' '+str(p.get('text','')) for p in pages)
    # A public directory link alone cannot establish the company identity.
    if not company_match(company,text): return {'status':'website_identity_unverified','people':[]}
    async def resolve(get):
        ids=[]
        if len(numbers)==1:ids=numbers
        elif len(numbers)>1:return {'status':'ambiguous_registration','people':[]}
        else:
            soup=BeautifulSoup(await get(BASE+'/search/companies?q='+quote(company)),'lxml')
            for li in soup.select('li.type-company'):
                a=li.select_one('a[href*="/company/"]')
                if not a:continue
                n=' '.join(a.stripped_strings)
                if company_key(company)!=company_key(n) or BAD_LINK.search(' '.join(li.stripped_strings)) or not local_match(lead,' '.join(li.stripped_strings),postcode):continue
                match=re.search(r'/company/('+NUMBER+r')\b',a.get('href',''),re.I)
                if match:ids.append(match[1].upper())
            ids=list(dict.fromkeys(ids))
        if len(ids)!=1:return {'status':'no_unique_company','people':[]}
        number=ids[0];url=BASE+'/company/'+number
        profile=BeautifulSoup(await get(url),'lxml')
        title=profile.select_one('h1')
        title=' '.join(title.stripped_strings) if title else ''
        # A legal-name match or a legal company name actually published on
        # the supplied official website (including trading-name disclosures).
        if not title or not (company_key(company)==company_key(title) or company_match(title,text)):return {'status':'company_name_mismatch','people':[]}
        status=profile.select_one('#company-status,dd[id="company-status"]')
        if not status or norm(status.get_text(' ',strip=True))!='active':return {'status':'company_inactive_or_unverified','people':[]}
        if not numbers and not local_match(lead,' '.join(profile.stripped_strings),postcode):return {'status':'registry_location_mismatch','people':[]}
        officers=url+'/officers'
        people=parse_officers(await get(officers))
        return {'status':'matched' if people else 'no_active_officers','company_name':title,'company_number':number,'source_url':officers,'people':people,'identity_basis':'official_registration_number' if numbers else ('exact_first_party_postcode' if postcode else 'existing_location_match')}
    if fetch:
        return await resolve(fetch)
    try:
        async with httpx.AsyncClient(timeout=8,follow_redirects=False,headers={'User-Agent':'LeadGen-AI public company verification/1.0','Accept':'text/html,application/xhtml+xml'}) as c:
            robots=await c.get(BASE+'/robots.txt')
            rp=RobotFileParser()
            if robots.status_code==200:rp.parse(robots.text.splitlines())
            elif robots.status_code==404:rp.parse([])
            else:return {'status':'robots_unavailable','people':[]}
            async def get(u):
                if not u.startswith(BASE+'/') or not rp.can_fetch('LeadGen-AI public company verification/1.0',u):raise ValueError('registry URL restricted')
                await asyncio.sleep(.6)
                r=await c.get(u);r.raise_for_status()
                return r.text[:1800000]
            return await asyncio.wait_for(resolve(get),timeout=32)
    except Exception as exc:
        return {'status':'unavailable','error':type(exc).__name__,'people':[]}
