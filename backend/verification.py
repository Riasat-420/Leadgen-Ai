"""Conservative field-level verification. Imported claims are never verified evidence."""
import asyncio
import csv
import datetime as dt
import io
import json
import os
import re
import threading
from urllib.parse import urlsplit

import httpx
from database import SessionLocal, VerifiedRecord, get_setting
from scrapers.site_crawler import crawl_website, normalise_phone

FIELDS = ('company_name', 'company_number', 'website', 'town', 'company_phone',
          'general_email', 'person_name', 'person_role', 'named_work_email',
          'direct_work_phone', 'linkedin_profile')
ALIASES = {
    'company_name': ['Company Name','business_name','companyName','company','name','title','xxVWCe'],
    'company_number': ['Company Number','company_number','registrationNumber'],
    'website': ['Company Website','website','websiteUrl','lcr4fd href'],
    'town': ['Town','city','town','location'],
    'address': ['address','fullAddress','street'],
    'company_phone': ['Business Phone','phone','phoneNumber','UsdlK'],
    'general_email': ['Business Email','email','emailAddress'],
    'person_name': ['Decision-maker Name','decision_maker_name','fullName'],
    'person_role': ['Decision-maker Job Title','decision_maker_title','jobTitle'],
    'named_work_email': ['Decision-maker Email','decision_maker_email'],
    'direct_work_phone': ['Decision-maker Phone','decision_maker_phone'],
    'linkedin_profile': ['LinkedIn Profile','linkedin_profile','linkedinUrl'],
    'maps_url': ['maps_url','googleMapsUrl','hfpxzc href'],
}
ROLE_EMAIL = re.compile(r'^(info|hello|contact|sales|enquiries|enquiry|office|admin|support|reception|bookings|team)@', re.I)
DIRECTOR = {'director', 'corporate-director', 'nominee-director'}


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def norm(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').casefold())


def domain(url):
    try:
        return (urlsplit(url if '://' in url else 'https://' + url).hostname or '').lower().removeprefix('www.')
    except ValueError:
        return ''


def number(value):
    value = re.sub(r'\s', '', str(value or '')).upper()
    if value.isdigit() and len(value) <= 8:
        value = value.zfill(8)
    return value if re.fullmatch(r'[A-Z0-9]{8}', value) else ''


def parse_input(text):
    text = text.lstrip('\ufeff').strip()
    if not text:
        raise ValueError('Paste data or choose a CSV, TSV or JSON file.')
    if text.startswith(('[', '{')):
        rows = json.loads(text)
        if isinstance(rows, dict): rows = rows.get('items', rows.get('data', [rows]))
    else:
        delimiter = '\t' if '\t' in text.splitlines()[0] else ','
        rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError('Expected an array of records or a table with a header row.')
    rows = [r for r in rows if any(str(v or '').strip() for v in r.values())]
    if not rows or len(rows) > 1000:
        raise ValueError('Each batch must contain 1–1000 non-empty rows.')
    return rows


def normalise(row, mapping=None, town='', country='United Kingdom'):
    result = {}
    lowered = {str(k).casefold(): v for k,v in row.items()}
    for field, names in ALIASES.items():
        keys = [mapping[field]] if mapping and mapping.get(field) else [field, *names]
        value = next((lowered[k.casefold()] for k in keys if lowered.get(k.casefold()) not in (None,'')), '')
        result[field] = str(value).strip() if isinstance(value, (str,int,float)) else ''
    result['town'] = result['town'] or town.strip()
    result['country'] = country
    result['company_number'] = number(result['company_number'])
    result['domain'] = domain(result['website'])
    if result['domain'] in ('google.com','maps.google.com','linkedin.com','scrap.io'):
        result['website'] = result['domain'] = ''
    for field in ('company_phone','direct_work_phone'):
        result[field] = normalise_phone(result[field], country)
    return result


def match(a, b):
    """Company number first; otherwise domain AND name AND town. Conflicts need review."""
    same_number = bool(a.get('company_number') and a['company_number'] == b.get('company_number'))
    # Domain punctuation is significant: a-b.co.uk is not ab.co.uk.
    same_identity = bool(a.get('domain') and a['domain'] == b.get('domain')) and all(
        a.get(k) and norm(a[k]) == norm(b.get(k)) for k in ('company_name','town'))
    if same_number or same_identity:
        conflicts = [k for k in ('company_number','domain','company_name','town','company_phone','general_email','person_name','named_work_email','direct_work_phone')
                     if a.get(k) and b.get(k) and
                     (a[k].casefold() != b[k].casefold() if k in ('domain','general_email','named_work_email')
                      else norm(a[k]) != norm(b[k]))]
        return 'conflict' if conflicts else 'duplicate'
    # Incomplete or overlapping identities must not silently merge.
    if (a.get('domain') and a['domain']==b.get('domain')) or (norm(a.get('company_name')) and norm(a['company_name'])==norm(b.get('company_name'))):
        return 'possible'
    return ''


def evidence(value, url, snippet, basis='official_website'):
    return {'value':str(value), 'source_url':url, 'evidence_snippet':str(snippet)[:1200],
            'checked_at':now(), 'basis':basis, 'status':'supported'}


def excerpt(text, value):
    pos = text.casefold().find(str(value).casefold())
    return text[max(0,pos-100):pos+len(str(value))+180] if pos >= 0 else str(value)


async def companies_house(identity, pages, key):
    out = {'status':'not_configured' if not key else 'not_matched', 'officers':[]}
    if not key: return out
    registered = identity.get('company_number')
    if not registered:
        candidates = set()
        for p in pages:
            candidates.update(number(n) for n in re.findall(r'(?:company|registration|registered)\s*(?:number|no\.?|#)\s*:?\s*([A-Z]{2}\d{6}|\d{7,8})\b',p.get('text',''), re.I))
        if len(candidates)==1: registered=candidates.pop()
    base = 'https://api.company-information.service.gov.uk'
    async with httpx.AsyncClient(auth=(key,''), timeout=12) as client:
        try:
            if not registered:
                r=await client.get(f'{base}/search/companies',params={'q':identity.get('company_name',''),'items_per_page':50})
                r.raise_for_status()
                matches=[item for item in r.json().get('items',[]) if norm(item.get('title'))==norm(identity.get('company_name'))
                    and norm(identity.get('town')) and norm(identity['town']) in norm(item.get('address',{}).get('locality',''))]
                if len(matches)!=1:
                    out['status']='ambiguous_search' if matches else 'no_exact_name_town_match'
                    return out
                registered=number(matches[0].get('company_number'))
                if not registered: return out
            r=await client.get(f'{base}/company/{registered}')
            r.raise_for_status(); profile=r.json()
            legal=profile.get('company_name','')
            explicit_number=any(re.search(r'(?<![A-Z0-9])'+re.escape(registered)+r'(?![A-Z0-9])',p.get('text',''),re.I) for p in pages)
            same_name=norm(legal)==norm(identity.get('company_name'))
            if not same_name and not explicit_number:
                return {**out,'status':'identity_conflict','company_number':registered,'legal_name':legal}
            source=f'https://find-and-update.company-information.service.gov.uk/company/{registered}'
            out.update(status='matched', company_number=registered, legal_name=legal,
                       company_status=profile.get('company_status'), source_url=source, checked_at=now())
            start=0
            while start < 1000:
                r=await client.get(f'{base}/company/{registered}/officers',params={'items_per_page':100,'start_index':start})
                r.raise_for_status(); data=r.json()
                for person in data.get('items',[]):
                    if not person.get('resigned_on') and person.get('officer_role') in DIRECTOR:
                        # Exclude residential/service addresses and dates of birth from stored evidence.
                        out['officers'].append({'name':person.get('name',''),'role':person.get('officer_role'),
                            'source_url':source+'/officers','checked_at':now()})
                start+=100
                if start>=data.get('total_results',0): break
            if start < data.get('total_results',0): out['officers_truncated']=True
        except (httpx.HTTPError, ValueError) as exc:
            out['status']='lookup_failed'
            out['error']=f'HTTP {exc.response.status_code}' if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__
    return out


async def verify(identity, key=''):
    result={'fields':{},'candidates':{},'issues':[], 'checked_at':now(), 'person_status':'not_found',
            'company_status':'unverified', 'contacts_status':'not_found'}
    crawl=await crawl_website(identity.get('website',''))
    pages=crawl.get('pages',[])
    result['crawl_status']=crawl['status']; result['crawl_errors']=crawl.get('errors',[])
    # Require the imported company name and locality on the same supplied-domain page.
    matched=[]
    for p in pages:
        text=p.get('text','')+' '+p.get('title','')
        name_ok=bool(norm(identity.get('company_name'))) and norm(identity['company_name']) in norm(text)
        town_ok=bool(norm(identity.get('town'))) and norm(identity['town']) in norm(text)
        if domain(p['url'])==identity.get('domain') and name_ok and town_ok:
            matched.append(p)
    fields=result['fields']
    if matched:
        p=matched[0]
        fields['company_name']=evidence(identity['company_name'],p['url'],excerpt(p['text'],identity['company_name']))
        fields['town']=evidence(identity['town'],p['url'],excerpt(p['text'],identity['town']))
        fields['website']=evidence(identity['website'],p['url'],p.get('title',''))
        result['company_status']='supported'
    else:
        result['issues'].append('Company name, town and supplied website could not be matched together; review identity.')
    official=[p for p in pages if domain(p['url'])==identity.get('domain')]
    try:
        registry=await asyncio.wait_for(companies_house(identity,official,key),timeout=45)
    except asyncio.TimeoutError:
        registry={'status':'lookup_failed','error':'Registry timeout','officers':[]}
    result['registry']=registry
    if registry['status']=='matched':
        fields['company_number']=evidence(registry['company_number'],registry['source_url'],
            f"{registry['legal_name']} — {registry['company_status']}",'companies_house')
        if registry.get('company_status')!='active': result['issues'].append('Companies House company is not active.')
    elif registry['status']=='identity_conflict': result['issues'].append('Companies House identity conflicts with the supplied business.')
    candidates={k:[] for k in ('company_phone','general_email','person_name')}
    people=[]
    for p in official:
        for phone in p.get('phones',[]):
            value=normalise_phone(phone,identity.get('country',''))
            candidates['company_phone'].append(evidence(value,p['url'],excerpt(p['text'],phone)))
        for email in p.get('emails',[]):
            if ROLE_EMAIL.match(email): candidates['general_email'].append(evidence(email,p['url'],excerpt(p['text'],email)))
            else: result['candidates'].setdefault('unattributed_email',[]).append(evidence(email,p['url'],excerpt(p['text'],email)))
        for person in p.get('people',[]):
            if not any(norm(person['name'])==norm(v['name']) for v in people): people.append(person)
    # A single current Companies House officer is an evidenced decision-maker
    # candidate. Multiple officers stay as candidates for a human to choose.
    for officer in registry.get('officers', []):
        if officer.get('name') and not any(norm(officer['name']) == norm(v.get('name')) for v in people):
            people.append({'name': officer['name'], 'title': 'Registered company director',
                           'source': officer.get('source_url', ''), 'basis': 'companies_house'})
    for k, values in candidates.items():
        unique={v['value']:v for v in values}
        if len(unique)==1 and matched: fields[k]=next(iter(unique.values()))
        elif unique:
            result['candidates'][k]=list(unique.values())
            if len(unique)>1: result['issues'].append(f'Multiple {k} values need selection.')
    result['candidates']['people']=people
    if len(people)==1 and matched:
        person=people[0]; url=person['source']
        basis=person.get('basis','explicit_person_markup')
        fields['person_name']=evidence(person['name'],url,json.dumps(person,ensure_ascii=False),basis)
        fields['person_role']=evidence(person['title'],url,json.dumps(person,ensure_ascii=False),basis)
        result['person_status']='supported' if matched else 'candidate_needs_company_review'
        email=person.get('email','').removeprefix('mailto:')
        if email and not ROLE_EMAIL.match(email) and any(email in p.get('emails',[]) for p in official if p['url']==url):
            fields['named_work_email']=evidence(email,url,json.dumps(person,ensure_ascii=False),'explicit_person_markup')
        # Telephone is intentionally not inferred from page/company contacts.
        work_phone=person.get('work_phone')
        if work_phone and normalise_phone(work_phone,identity.get('country',''))!=fields.get('company_phone',{}).get('value'):
            fields['direct_work_phone']=evidence(normalise_phone(work_phone,identity.get('country','')),url,
                json.dumps(person,ensure_ascii=False),'explicit_work_contact')
    elif len(people)>1:
        result['issues'].append('Multiple people found; choose a decision-maker from the evidence.')
    else:
        result['issues'].append('A decision-maker name and role need a public source before this record can be approved.')
    # Registered director is its own fact, never promoted to owner/MD or direct contact.
    if registry.get('officers'):
        result['candidates']['current_directors']=registry['officers']
        if 'person_name' in fields:
            person_tokens=sorted(re.findall(r'\w+',fields['person_name']['value'].casefold()))
            if any(person_tokens==sorted(re.findall(r'\w+',o['name'].casefold())) for o in registry['officers']):
                result['person_status']='website_and_current_director'
    if any(k in fields for k in ('company_phone','general_email','named_work_email','direct_work_phone')):
        result['contacts_status']='published_not_tested'
    for k in ('company_phone','general_email','named_work_email','direct_work_phone','person_name','person_role'):
        if identity.get(k) and k in fields and norm(identity[k])!=norm(fields[k]['value']):
            result['issues'].append(f'Imported {k} differs from the official source.')
    result['notes']='Publicly published details only. Phone not called; inbox not tested. Director is not proof of ownership or executive role.'
    return result


_worker_lock=threading.Lock()


def process_queue():
    if not _worker_lock.acquire(blocking=False): return
    try:
        while True:
            with SessionLocal() as db:
                row=db.query(VerifiedRecord).filter_by(state='pending').order_by(VerifiedRecord.id).first()
                if not row: return
                row.state='running'; db.commit()
                identity=json.loads(row.identity)
                old_result=json.loads(row.result or '{}')
                try:
                    key=get_setting('companies_house_api_key','') or os.getenv('COMPANIES_HOUSE_API_KEY','')
                    result=asyncio.run(verify(identity,key))
                    row.state='ready' if result['company_status']=='supported' and not result['issues'] else 'review'
                except Exception as exc:
                    row.state='review'
                    result={'fields':{},'issues':['Verification failed: '+type(exc).__name__], 'checked_at':now()}
                for key in ('reviews','matches','existing_lead_ids'):
                    if key in old_result: result[key]=old_result[key]
                row.result=json.dumps(result,ensure_ascii=False); db.commit()
    finally:
        _worker_lock.release()
        # An import can arrive between the empty-queue read and release.
        with SessionLocal() as db:
            pending=db.query(VerifiedRecord.id).filter_by(state='pending').first()
        if pending: threading.Thread(target=process_queue,daemon=True).start()


def recover():
    with SessionLocal() as db:
        db.query(VerifiedRecord).filter_by(state='running').update({'state':'pending'})
        db.commit()
    threading.Thread(target=process_queue,daemon=True).start()
