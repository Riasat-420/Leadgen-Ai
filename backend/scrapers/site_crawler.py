"""Bounded public-site contact crawler, independent of Codex, MCP and AI keys."""
import asyncio
import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlsplit, urldefrag, urlunsplit, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from scrapers.email_extractor import HEADERS, _extract_emails_from_html, JUNK_PATTERNS
from config import SCRAPE_PROXY
from research.safeguards import LIMITED, suitable
from research.research_cache import CACHE
from research.qualification import phone as verified_phone, email as verified_email, shared_email, name_match, ROLE as DECISION_ROLE

CONTACT = re.compile(r'contact|about|team|people|leadership|staff|management|career|job|vacanc|hiring|get.in.touch|work.with.us|work.with|tender|partner|director|founder|our.story|who.we.are|our.company|meet.the|key.contacts|agents|consultants|office|branch', re.I)
ROLE = re.compile(r'owner|founder|director|manager|chief|president|partner', re.I)

def canonical_contact_url(url):
    """Preserve meaningful profile IDs but collapse locale/tracking variants."""
    p=urlsplit(url)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:return ''
    ignored={'display-currency','currency','locale','lang','country','fbclid','gclid','msclkid','ref','source','_gl','_ga'}
    query=urlencode(sorted((k,v) for k,v in parse_qsl(p.query,keep_blank_values=True)
                           if k.lower() not in ignored and not k.lower().startswith('utm_')))
    return urlunsplit((p.scheme,p.netloc.lower(),p.path or '/',query,''))

def contact_url_key(url):
    p=urlsplit(canonical_contact_url(url))
    return ((p.hostname or '').removeprefix('www.'),p.path.rstrip('/') or '/',p.query)

def contact_candidate(url):
    p=urlsplit(url)
    path=p.path.lower()
    if re.search(r'/(?:products?|collections?|shop|cart|basket|checkout|account|search|blogs?|news|properties|property|listings|privacy|terms|policies/privacy[^/]*)(?:/|$)',path):
        return False
    return bool(CONTACT.search(path) or re.search(r'/policies/contact-information/?$',path))

def ordered_contact_links(links,domain,seen=()):
    visited={contact_url_key(u) for u in seen};result={}
    for u in links:
        try:
            u=canonical_contact_url(u)
            if not u or (urlsplit(u).hostname or '').removeprefix('www.').lower()!=domain or not contact_candidate(u):continue
            key=contact_url_key(u)
            if key not in visited:result.setdefault(key,u)
        except ValueError:continue
    return sorted(result.values(),key=contact_link_priority)

def contact_link_priority(url):
    """Prefer public contact and staff profiles over recruitment/content pages."""
    path=urlsplit(url).path.rstrip('/').lower()
    if re.search(r'/(?:contact(?:-us)?|get-in-touch)(?:/|$)',path): return 0
    if re.search(r'/(?:work-with-us|tenders?|our-people|our-team|directors|partners|key-contacts)(?:[-/]|$)',path): return 1
    if re.search(r'/(?:team|people|staff|leadership|management|consultants?|member|members)/[^/]+',path): return 1
    if re.search(r'/(?:team|people|staff|leadership|management|consultants?|members|meet-the-team)(?:[-/]|$)',path): return 2
    if re.search(r'/(?:work-with-us|tenders?|our-people|our-team|meet-the-team|directors|partners|key-contacts|agent-profiles)(?:[-/]|$)',path): return 2
    if re.search(r'/(?:about|our-story|our-company|who-we-are)(?:[-/]|$)',path): return 3
    if re.search(r'/(?:offices?|locations?|branches?)(?:/|$)',path): return 4
    if re.search(r'career|job|vacanc|hiring',path): return 5
    return 4



def normalise_phone(value, country=''):
    if (country or '').lower() in ('uk', 'gb', 'united kingdom', 'scotland', 'england', 'wales', 'northern ireland'):
        return verified_phone(value, country)
    value = re.sub(r'[^\d+]', '', value or '')
    if country.lower() in ('uk', 'gb', 'united kingdom', 'scotland', 'england', 'wales', 'northern ireland'):
        if value.startswith('+44'):
            value = '0' + value[3:].lstrip('0')
        elif value.startswith('0044'):
            value = '0' + value[4:].lstrip('0')
    return value


async def public_url(url):
    from research.safeguards import permitted_url
    if not permitted_url(url):raise ValueError('Website not permitted for automated research')
    p = urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise ValueError('Only public HTTP(S) websites are supported')
    addresses = await asyncio.get_running_loop().getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Private or local network website rejected')


def parse_page(html, url):
    soup = BeautifulSoup(html, 'lxml')
    emails = [e for e in _extract_emails_from_html(html) if not JUNK_PATTERNS.search(e) and len(e) <= 100]
    phones, socials, links, people = [], [], [], []
    product_url = None
    for a in soup.select('a[href]'):
        href = a.get('href', '')
        if href.lower().startswith('tel:'):
            phones.append(href[4:].split('?')[0])
        absolute = urldefrag(urljoin(url, href))[0]
        host = (urlsplit(absolute).hostname or '').lower()
        if any(host == d or host.endswith('.'+d) for d in ('linkedin.com','facebook.com','instagram.com','x.com','twitter.com')):
            socials.append(absolute)
        # One linked product detail page can prove that a store accepts orders.
        # Never request a cart action, checkout, search or account URL.
        if not product_url and re.fullmatch(r'/products?/[a-zA-Z0-9_-]+/?',urlsplit(absolute).path):
            if (host.removeprefix('www.')==(urlsplit(url).hostname or '').removeprefix('www.')
                    and urlsplit(absolute).scheme=='https' and not urlsplit(absolute).query):
                product_url=canonical_contact_url(absolute)
        if contact_candidate(absolute) and not re.search(r'login|sign.in|logout|privacy|cookies?|terms',absolute,re.I):
            links.append(canonical_contact_url(absolute))
    # Read visible work-contact details, not just clickable links.
    visible = soup.get_text(" ", strip=True)
    phone_pattern = re.compile(r"(?<![\d\w])(?:\+44\s*(?:\(0\)\s*)?|0044\s*|0)(?:\(?\d{2,5}\)?[\s.-]*)\d{3,4}[\s.-]*\d{3,4}(?!\d)")
    phones.extend(phone_pattern.findall(visible))
    # Capture purpose near each actual number. A footer elsewhere on the
    # page must not turn a privacy or applicant line into a sales route.
    phone_context = {}
    denied = set()
    for node in soup.select('a[href^="tel:"],p,li,td,span,div,address'):
        text = node.get_text(' ', strip=True)
        href = node.get('href', '')
        if len(text) > 250 and not href.startswith('tel:'):
            continue
        values = phone_pattern.findall(text)
        if href.startswith('tel:'):
            values.append(href[4:].split('?')[0])
        if not values:
            continue
        context = text
        if node.parent and node.parent.name not in ('body','html','main'):
            parent = node.parent.get_text(' ',strip=True)
            if len(parent) <= 180 and len(set(phone_pattern.findall(parent))) <= 1:
                context = parent
        context = ' '.join((context, node.get('aria-label',''), node.get('title',''), href)).strip()
        for raw in values:
            number = verified_phone(raw,'UK')
            if not number:
                continue
            if LIMITED.search(context):
                denied.add(number)
            if number not in phone_context or len(context) > len(phone_context[number]):
                phone_context[number] = context[:400]
    def walk(obj):
        if isinstance(obj, list):
            for item in obj: walk(item)
        elif isinstance(obj, dict):
            kind = obj.get('@type', '')
            if (kind == 'Person' or isinstance(kind, list) and 'Person' in kind) and isinstance(obj.get('name'), str) and ROLE.search(str(obj.get('jobTitle', ''))):
                person={'name':obj['name'], 'title':str(obj['jobTitle']), 'email':obj.get('email') if isinstance(obj.get('email'), str) else '', 'source':url}
                points=obj.get('contactPoint',[])
                if isinstance(points,dict): points=[points]
                for point in points if isinstance(points,list) else []:
                    if isinstance(point,dict) and re.search(r'\b(work|business|direct)\b',str(point.get('contactType','')),re.I) and isinstance(point.get('telephone'),str):
                        person['work_phone']=point['telephone']
                if not person.get('work_phone') and isinstance(obj.get('telephone'),str):
                    person['work_phone']=obj['telephone']
                if isinstance(obj.get('sameAs'),str): person['socials']=[obj['sameAs']]
                elif isinstance(obj.get('sameAs'),list): person['socials']=[v for v in obj['sameAs'] if isinstance(v,str)]
                person['evidence_excerpt']=json.dumps({k:obj.get(k) for k in ('name','jobTitle','telephone','email','contactPoint') if obj.get(k)},ensure_ascii=False)[:700]
                people.append(person)
            for v in obj.values():
                if isinstance(v, (dict, list)): walk(v)
    for tag in soup.select('script[type="application/ld+json"]'):
        try: walk(json.loads(tag.string or tag.get_text()))
        except (ValueError, TypeError): pass
    # NHS practice staff cards explicitly pair a person's heading and role.
    for card in soup.select('.nhsuk-card__content'):
        heading = card.select_one('.nhsuk-card__heading')
        description = card.select_one('.nhsuk-card__description')
        if not heading or not description:
            continue
        name = heading.get_text(' ',strip=True)
        if re.search(r'\b(our|team|management|staff|contact|practice|surgery)\b',name,re.I):
            continue
        if not re.fullmatch(r"(?:Dr\.? )?[A-Za-z][A-Za-z'’.-]*(?:\s+[A-Za-z][A-Za-z'’.-]*){1,4}",name):
            continue
        title = next((p.get_text(' ',strip=True) for p in description.select('p')
                      if re.fullmatch(r'(?:Deputy |Assistant |Senior )?(?:Practice Manager|Business Manager|Managing Partner|GP Partner|Partner|Practice Director)',
                                      p.get_text(' ',strip=True),re.I)),None)
        if title:
            person = {'name':name,'title':title,'email':'','source':url}
            if person not in people:
                people.append(person)
    # Ordinary team cards: the closest container must contain exactly one
    # plausible person heading, a published leadership role, and their contact.
    person_name = re.compile(r"^(?:Dr\.? )?[^\W\d_][\w.'’-]*(?:\s+[^\W\d_][\w.'’-]*){1,4}$",re.UNICODE)
    bad_name = re.compile(r"\b(our|team|about|contact|management|staff|office|property|estate|agency|services|welcome|meet|director|manager|support|email|phone|call|sales|company|job|vacanc(?:y|ies)|shift)\b",re.I)
    def heading_name(tag):
        v=tag.get_text(" ",strip=True)
        return v if person_name.fullmatch(v) and not bad_name.search(v) else ""
    def find_card_contacts(card):
        text=card.get_text(" ",strip=True)
        es=[verified_email(a.get('href','')[7:].split('?')[0]) for a in card.select('a[href^="mailto:"]')]
        es.extend(verified_email(v) for v in _extract_emails_from_html(str(card)))
        ps=[a.get('href','')[4:].split('?')[0] for a in card.select('a[href^="tel:"]')]
        ps.extend(phone_pattern.findall(text))
        es=list(dict.fromkeys(e for e in es if e and not JUNK_PATTERNS.search(e)))
        # Normalize for distinctness, keeping original format until country is known.
        pd={}
        for v in ps:
            key=verified_phone(v,'UK') or re.sub(r'\D','',v)
            if len(key)>=7: pd.setdefault(key,v)
        return es,list(pd.values())
    personal_emails, personal_phones=set(),set()
    # Main-office routes are explicit even when the same number is printed
    # in staff cards. A shared switchboard is never an individual's direct line.
    office_keys=set()
    for area in soup.select('header,footer,.contact-details,.office-contact,[itemprop="contactPoint"]'):
        _, nums=find_card_contacts(area)
        office_keys.update(verified_phone(v,'UK') or re.sub(r'\D','',v) for v in nums)
    for node in soup.find_all(['p','div','span','li']):
        t=node.get_text(' ',strip=True)
        if len(t)<=180 and re.search(r'\b(?:main office|office(?: telephone| phone| tel)?\s*:|switchboard|general enquiries|reception)\b',t,re.I):
            office_keys.update(verified_phone(v,'UK') or re.sub(r'\D','',v) for v in phone_pattern.findall(t))

    for heading in soup.select('h1,h2,h3,h4,h5,[itemprop="name"],.team-name,.person-name,.staff-name'):
        name=heading_name(heading)
        if not name: continue
        for card in list(heading.parents)[:5]:
            if card.name in ('body','html','main','nav','footer','header'): break
            text=card.get_text(' ',strip=True)
            if len(text)>1800: break
            heads=[heading_name(h) for h in card.select('h1,h2,h3,h4,h5,[itemprop="name"],.team-name,.person-name,.staff-name')]
            if len(set(h for h in heads if h))>1: break
            title=next((v for tag in card.select('p,span,h3,h4,h5,div,[itemprop="jobTitle"]')
                        if (v:=tag.get_text(' ',strip=True)) and len(v)<=100 and len(v.split())<=10
                        and DECISION_ROLE.search(v) and not re.search(r'@|https?://|\d{5,}|contact|call|email',v,re.I)
                        and v!=name),None)
            if not title: continue
            es,ps=find_card_contacts(card)
            personal_emails.update(es)
            personal_phones.update(verified_phone(v,'UK') or re.sub(r'\D','',v) for v in ps)
            personal=[e for e in es if not shared_email(e)]
            person={'name':name,'title':title,'email':personal[0] if len(personal)==1 else '', 'source':url}
            individual_ps=[v for v in ps if (verified_phone(v,'UK') or re.sub(r'\D','',v)) not in office_keys]
            person['evidence_excerpt']=(text+' '+' '.join(a['href'] for a in card.select('a[href^="tel:"],a[href^="mailto:"]')))[:700]
            if len(individual_ps)==1: person['work_phone']=individual_ps[0]
            social=[]
            for a in card.select('a[href]'):
                u=urljoin(url,a['href'])
                if u in socials and '/company/' not in u: social.append(u)
            if social: person['socials']=list(dict.fromkeys(social))
            people.append(person)
            # Continue only if this smallest card has no contact, to allow a
            # surrounding single-person card with its sibling contact fields.
            if es or ps: break
    # Dedicated agent profile pages may render contact buttons outside the
    # smallest team card. Accept only explicitly person-labelled mailto/tel
    # buttons on an individual URL whose slug matches the full name.
    profile_path=urlsplit(url).path.lower()
    if re.search(r'/(?:team|people|staff|agent-profiles?|agents|consultants?|our-team|our-people|members)/[^/]+',profile_path):
        slug=re.sub(r'[^a-z]+',' ',profile_path.rsplit('/',1)[-1].removesuffix('.html')).strip()
        for heading in soup.select('h1,h2'):
            raw=heading.get_text(' ',strip=True)
            bits=re.split(r'\s+(?:[–—-]|\|)\s+',raw,maxsplit=1)
            candidate=bits[0].strip()
            if not person_name.fullmatch(candidate) or bad_name.search(candidate):continue
            parts=re.findall(r'[a-z]+',candidate.lower())
            if len(parts)<2 or not all(part in slug.split() for part in (parts[0],parts[-1])):continue
            title=bits[1] if len(bits)>1 and DECISION_ROLE.search(bits[1]) else ''
            if not title:
                for near in list(heading.find_next_siblings(['p','div','span','h2','h3','h4']))[:4]:
                    t=near.get_text(' ',strip=True)
                    if len(t)<=100 and len(t.split())<=10 and DECISION_ROLE.search(t) and not re.search(r'@|https?://|\d{5,}|contact|call|email',t,re.I):
                        title=t;break
            if not title:continue
            ems=[];nums=[]
            for a in soup.select('a[href^="mailto:"],a[href^="tel:"]'):
                label=' '.join([a.get_text(' ',strip=True),str(a.get('aria-label','')),str(a.get('title',''))]).lower()
                if not re.search(r'\b(?:email|call|phone|mobile|contact|telephone)\b',label):continue
                if not (re.search(r'\b'+re.escape(parts[0])+r'\b',label) or all(x in label for x in parts)):continue
                href=a.get('href','')
                if href.startswith('mailto:'):
                    em=verified_email(href[7:].split('?')[0])
                    if em and not shared_email(em) and em.split('@')[0].find(parts[0])>=0:ems.append(em)
                elif href.startswith('tel:'):
                    value=href[4:].split('?')[0]; key=verified_phone(value,'UK') or re.sub(r'\D','',value)
                    if key and key not in office_keys:nums.append(value)
            ems=list(dict.fromkeys(ems));nums=list(dict.fromkeys(nums))
            pe={'name':candidate,'title':title,'email':ems[0] if len(ems)==1 else '', 'source':url}
            if len(nums)==1:pe['work_phone']=nums[0]
            if pe.get('email') or pe.get('work_phone'):
                pe['evidence_excerpt']=' '.join([raw,title,*ems,*nums])[:700]
                people.append(pe)
                if pe.get('email'):personal_emails.add(pe['email'])
                if pe.get('work_phone'):personal_phones.add(verified_phone(pe['work_phone'],'UK') or re.sub(r'\D','',pe['work_phone']))
            break
    # Numbers printed under several different names are shared, even when
    # not explicitly labelled as an office line. Preserve them as business routes.
    owners={}
    for person in people:
        if person.get('work_phone'):
            key=verified_phone(person['work_phone'],'UK') or re.sub(r'\D','',person['work_phone'])
            owners.setdefault(key,set()).add(person.get('name','').strip().casefold())
    shared_keys=office_keys|denied|{k for k,names in owners.items() if len(names)>1}
    for person in people:
        if person.get('work_phone') and (verified_phone(person['work_phone'],'UK') or re.sub(r'\D','',person['work_phone'])) in shared_keys:
            person.pop('work_phone',None)
    personal_phones.difference_update(shared_keys)
    for person in people:
        if person.get('email'): personal_emails.add(verified_email(person['email']))
        if person.get('work_phone'):
            personal_phones.add(verified_phone(person['work_phone'],'UK') or re.sub(r'\D','',person['work_phone']))
    # An organisation inbox must be a shared/company-designated route. A phone
    # found only on someone's profile never becomes the business switchboard.
    business_emails=[e for e in emails if shared_email(e)]
    general_phone_candidates=[]
    path=urlsplit(url).path.rstrip('/').lower()
    if not path or re.search(r'/(?:contact|get-in-touch|about|locations?|offices?|branches?)(?:[-/]|$)',path):
        general_phone_candidates.extend(phones)
    for area in soup.select('header,footer,[itemprop="contactPoint"],.contact-details,.office-contact'):
        _, values=find_card_contacts(area)
        general_phone_candidates.extend(values)
    general_phone_candidates.extend(v for v in phones if (verified_phone(v,'UK') or re.sub(r'\D','',v)) in shared_keys)
    business_phones=list(dict.fromkeys(v for v in general_phone_candidates if verified_phone(v,'UK') not in denied and (verified_phone(v,'UK') or re.sub(r'\D','',v)) not in personal_phones))
    # Prefer a conventional contact path and root-contained official links.
    # Never rely on unverified data from another site.

    for tag in soup(['script','style','noscript']): tag.decompose()
    text = soup.get_text(' ', strip=True)
    meta = soup.find('meta', attrs={'name':'description'})
    from research.company_registry import NUMBER
    company_numbers=[]
    for a in soup.select('a[href]'):
        link=urlsplit(urljoin(url,a.get('href','')))
        m=re.fullmatch(r'/company/('+NUMBER+r')(?:/officers)?/?',link.path,re.I)
        if link.hostname=='find-and-update.company-information.service.gov.uk' and m:company_numbers.append(m[1].upper())
    # Require a transactional control and a product signal, not a generic shop link.
    cart=soup.select_one('form[action*="/cart/add"],button[name="add"],[data-add-to-cart],a[href$="/basket"],a[href$="/cart"]')
    product=soup.select_one('[itemtype*="schema.org/Product"],a[href*="/products/"],a[href*="/product/"],[itemprop="price"]')
    retail_excerpt=' | '.join(str(node).split('>',1)[0][:220]+'>' for node in (cart,product) if node)
    return {'product_url':product_url,'phone_context':phone_context,'retail_controls':bool(cart and product),'retail_excerpt':retail_excerpt,'company_numbers':list(dict.fromkeys(company_numbers)), 'emails':list(dict.fromkeys(emails)), 'phones':list(dict.fromkeys(phones)), 'business_emails':list(dict.fromkeys(business_emails)), 'business_phones':list(dict.fromkeys(business_phones)), 'socials':list(dict.fromkeys(socials)), 'people':people, 'links':links, 'title':soup.title.get_text(' ', strip=True) if soup.title else '', 'description':meta.get('content','') if meta else '', 'text':text[:14000], 'has_contact_form':bool(soup.select('form input, form textarea'))}


def fetched_urls(result):return [p["url"] for p in result.get("pages",[]) if p.get("url")]


async def crawl_website(url, max_pages=6, budget=28, *, paced=False, verify_store=False):
    result = {'status':'failed', 'pages':[], 'emails':[], 'phones':[], 'socials':[], 'people':[], 'errors':[]}
    if not url:
        result['status']='no_website'
        return result
    if '://' not in url: url='https://'+url
    try:
        domain=(urlsplit(url).hostname or '').removeprefix('www.')
    except ValueError:
        result['errors'].append({'url':url,'error':'Invalid website URL'})
        return result
    product_url = None
    queue, seen, fetched = [canonical_contact_url(url) or url], set(), set()
    rules={}
    async def crawl():
        nonlocal queue, product_url
        async with httpx.AsyncClient(headers=HEADERS, timeout=7, follow_redirects=False,
                                     proxy=SCRAPE_PROXY or None) as client:
            async def allowed(target):
                p=urlsplit(target);root=f'{p.scheme}://{p.netloc}'
                if root not in rules:
                    await public_url(root)
                    if paced:await CACHE.rate_limit(root,2)
                    res=await client.get(root+'/robots.txt')
                    if res.status_code not in (200,404):return False
                    rp=RobotFileParser();rp.parse(res.text[:200000].splitlines() if res.status_code==200 else [])
                    rules[root]=rp
                if paced:
                    await CACHE.rate_limit(root,max(2,rules[root].crawl_delay('*') or 0))
                return rules[root].can_fetch('*',target)
            while queue and len(seen) < max_pages:
                target=queue.pop(0);key=contact_url_key(target)
                if key in seen:continue
                seen.add(key)
                try:
                    response=None
                    for _ in range(5):
                        await public_url(target)
                        if not await allowed(target):
                            result['errors'].append({'url':target,'error':'robots_or_access'})
                            break
                        response=await client.get(target)
                        if response.is_redirect:
                            target=urljoin(target,response.headers['location'])
                            if paced and urlsplit(target).scheme!='https':break
                            if (urlsplit(target).hostname or '').removeprefix('www.').lower()!=domain:break
                            continue
                        break
                    if response is None:continue
                    if response.status_code in (401,403,429):
                        result['errors'].append({'url':target,'error':f'HTTP_{response.status_code}'})
                        break
                    if response.is_redirect:continue
                    response.raise_for_status()
                    if 'html' not in response.headers.get('content-type','text/html'):continue
                    actual=str(response.url);actual_key=contact_url_key(actual)
                    if actual_key in fetched:continue
                    fetched.add(actual_key)
                    if re.search(r'<title[^>]*>\s*(?:just a moment|access denied|captcha|verify you are human)',response.text[:8000],re.I):
                        result['errors'].append({'url':actual,'error':'challenge'})
                        break
                    data=parse_page(response.text[:2_000_000],actual)
                    result['pages'].append({'url':actual,**{k:v for k,v in data.items() if k!='links'}})
                    for k in ('emails','phones','socials','people'):
                        for value in data[k]:
                            if value not in result[k]:result[k].append(value)
                    if verify_store and not product_url:
                        product_url=data.get('product_url')
                    need_product=bool(verify_store and product_url and not any(
                        pg.get('retail_controls') or re.search(r'\b(?:add to (?:cart|basket|bag)|secure checkout)\b',pg.get('text',''),re.I)
                        for pg in result['pages']))
                    if not need_product and (any(p.get('email') and p.get('work_phone') for p in result['people']) and
                            any(p.get('business_emails') for p in result['pages']) and
                            any(p.get('business_phones') for p in result['pages'])):break
                    host=(urlsplit(actual).hostname or '').removeprefix('www.').lower()
                    queue=ordered_contact_links(data['links']+queue,host,[*fetched_urls(result),actual])
                    queue=[u for u in queue if contact_url_key(u) not in seen]
                    if need_product and contact_url_key(product_url) not in seen:
                        queue.insert(min(len(queue),2,max(0,max_pages-len(seen)-1)),product_url)
                    # Guess only if a home page has no published contact/about links.
                    if not paced and len(result['pages'])==1 and not queue and not urlsplit(actual).path.strip('/'):
                        queue=ordered_contact_links([urljoin(actual,'/contact'),urljoin(actual,'/about')],host,[actual])
                except Exception as exc:
                    result['errors'].append({'url':target,'error':str(getattr(getattr(exc,'response',None),'status_code','') or type(exc).__name__)})
                    if isinstance(exc,ValueError) and not result['pages']:return
    try: await asyncio.wait_for(crawl(),timeout=budget)
    except asyncio.TimeoutError: result['errors'].append({'url':url,'error':'Crawl time budget reached'})
    if result['pages']: result['status']='partial' if result['errors'] else 'completed'
    result['emails'].sort(key=lambda e:(e.split('@')[-1]!=domain, e.split('@')[0] not in ('info','hello','contact','sales','enquiries','office'),e))
    return result


def apply_crawl(lead, result):
    lead.crawl_status=result.get('status','failed')
    lead.website_data=json.dumps(result,ensure_ascii=False)
    pages=result.get('pages',[])
    if pages:
        page=pages[0]
        lead.website_loads=True
        lead.page_title=page.get('title') or lead.page_title
        lead.meta_description=page.get('description') or lead.meta_description
        lead.has_contact_form=any(p.get('has_contact_form') for p in pages)
        lead.source_urls='\n'.join(dict.fromkeys((lead.source_urls or '').splitlines()+[p['url'] for p in pages if p.get('url')]))
    country=lead.country or ''
    people=result.get('people',[])
    # Aggregate across the whole official site. A number in a named card may
    # also be the general office line on a separate page.
    official_office={normalise_phone(v,country) for p in pages for v in p.get('business_phones',[]) if normalise_phone(v,country)}
    named_phone_owners={}
    for pe in people:
        v=normalise_phone(pe.get('work_phone'),country) if pe.get('work_phone') else ''
        if v:named_phone_owners.setdefault(v,set()).add(str(pe.get('name','')).strip().casefold())
    shared=official_office|{v for v,names in named_phone_owners.items() if len(names)>1}
    for pe in people:
        if pe.get('work_phone') and normalise_phone(pe.get('work_phone'),country) in shared:
            pe.pop('work_phone',None)
    if lead.decision_maker_phone and normalise_phone(lead.decision_maker_phone,country) in shared:
        lead.decision_maker_phone=None
    eligible=[p for p in people if p.get('name') and DECISION_ROLE.search(p.get('title',''))]
    # Merge only evidence belonging to the same named person; prefer a fully
    # evidenced senior contact, not merely the first card on the page.
    grouped={}
    for person in eligible:
        key=person['name'].casefold().strip()
        group=grouped.setdefault(key,[])
        group.append(person)
    candidates=[]
    for group in grouped.values():
        em=list(dict.fromkeys(verified_email(p.get('email')) for p in group if verified_email(p.get('email')) and not shared_email(p.get('email'))))
        ph=list(dict.fromkeys(normalise_phone(p.get('work_phone'),country) for p in group if p.get('work_phone') and normalise_phone(p.get('work_phone'),country)))
        person=group[0]
        candidates.append((person, em[0] if len(em)==1 else '',ph[0] if len(ph)==1 else '',group))
    candidates.sort(key=lambda x:(bool(x[1])+bool(x[2]),bool(re.search(r'owner|founder|director|chief|ceo|partner',x[0]['title'],re.I))),reverse=True)
    selected=next((item for item in candidates if name_match(item[0]['name'],lead.decision_maker_name)),None)
    if not selected and not lead.decision_maker_name and candidates: selected=candidates[0]
    # Existing names can be stale or missing contact details. Prefer a fully
    # sourced alternative at the same company when the old contact is incomplete.
    alternative=next((c for c in candidates if c[1] and c[2]),None)
    if alternative and (not selected or not (selected[1] and selected[2])):
        selected=alternative
    if selected:
        person,em,ph,group=selected
        if lead.decision_maker_name and not name_match(person['name'],lead.decision_maker_name):
            # Never associate the previous person's contact details with a new name.
            lead.decision_maker_email=None
            lead.decision_maker_phone=None
            lead.linkedin_profile=None
        lead.decision_maker_name=person['name']
        lead.decision_maker_title=person['title']
        if em: lead.decision_maker_email=em
        if ph: lead.decision_maker_phone=ph
        profiles=[u for p in group for u in p.get('socials',[]) if isinstance(u,str) and any(d in (urlsplit(u).hostname or '') for d in ('linkedin.com','facebook.com','instagram.com'))]
        if profiles: lead.linkedin_profile=next((u for u in profiles if 'linkedin.com/in/' in u),profiles[0])
    personal_emails={verified_email(p.get('email')) for p in people if p.get('email')}
    personal_phones={normalise_phone(p.get('work_phone'),country) for p in people if p.get('work_phone')}
    business_emails=[verified_email(e) for p in pages for e in p.get('business_emails',[]) if verified_email(e) and verified_email(e) not in personal_emails]
    business_phones=[normalise_phone(v,country) for p in pages for v in p.get('business_phones',[]) if normalise_phone(v,country) and normalise_phone(v,country) not in personal_phones]
    if not pages: business_emails=[verified_email(e) for e in result.get('emails',[]) if shared_email(e) and verified_email(e) not in personal_emails]
    if verified_email(lead.email) in personal_emails: lead.email=None
    if normalise_phone(lead.phone,country) in personal_phones: lead.phone=None
    if business_emails and (not lead.email or (pages and verified_email(lead.email) not in business_emails)): lead.email=business_emails[0]
    business_phones.sort(key=lambda n: not suitable(n))
    if business_phones and normalise_phone(lead.phone,country) not in business_phones: lead.phone=business_phones[0]
    if lead.phone: lead.phone=normalise_phone(lead.phone,country) or None
    if lead.decision_maker_phone: lead.decision_maker_phone=normalise_phone(lead.decision_maker_phone,country) or None
    if verified_email(lead.email) and verified_email(lead.email)==verified_email(lead.decision_maker_email): lead.email=None
    if lead.phone and lead.phone==lead.decision_maker_phone: lead.decision_maker_phone=None
