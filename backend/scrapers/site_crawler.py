"""Bounded public-site contact crawler, independent of Codex, MCP and AI keys."""
import asyncio
import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlsplit, urldefrag

import httpx
from bs4 import BeautifulSoup
from scrapers.email_extractor import HEADERS, _extract_emails_from_html, JUNK_PATTERNS
from config import SCRAPE_PROXY

CONTACT = re.compile(r'contact|about|team|people|leadership|staff|management|career|job|vacanc|hiring', re.I)
ROLE = re.compile(r'owner|founder|director|manager|chief|president|partner', re.I)


def normalise_phone(value, country=''):
    value = re.sub(r'[^\d+]', '', value or '')
    if country.lower() in ('uk', 'gb', 'united kingdom', 'scotland', 'england', 'wales', 'northern ireland'):
        if value.startswith('+44'):
            value = '0' + value[3:].lstrip('0')
        elif value.startswith('0044'):
            value = '0' + value[4:].lstrip('0')
    return value


async def public_url(url):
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
    for a in soup.select('a[href]'):
        href = a.get('href', '')
        if href.lower().startswith('tel:'):
            phones.append(href[4:].split('?')[0])
        absolute = urldefrag(urljoin(url, href))[0]
        host = (urlsplit(absolute).hostname or '').lower()
        if any(host == d or host.endswith('.'+d) for d in ('linkedin.com','facebook.com','instagram.com','x.com','twitter.com')):
            socials.append(absolute)
        if CONTACT.search(a.get_text(' ', strip=True) + ' ' + href) and not re.search(r'login|/account/|sign.in|logout',absolute,re.I):
            links.append(absolute)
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
    for tag in soup(['script','style','noscript']): tag.decompose()
    text = soup.get_text(' ', strip=True)
    meta = soup.find('meta', attrs={'name':'description'})
    return {'emails':list(dict.fromkeys(emails)), 'phones':list(dict.fromkeys(phones)), 'socials':list(dict.fromkeys(socials)), 'people':people, 'links':links, 'title':soup.title.get_text(' ', strip=True) if soup.title else '', 'description':meta.get('content','') if meta else '', 'text':text[:14000], 'has_contact_form':bool(soup.select('form input, form textarea'))}


async def crawl_website(url, max_pages=6, budget=45):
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
    queue, seen = [url], set()
    for path in ('/contact', '/about', '/team', '/careers', '/jobs', '/vacancies'):
        queue.append(urljoin(url.rstrip('/') + '/', path.lstrip('/')))
    async def crawl():
        nonlocal queue
        async with httpx.AsyncClient(headers=HEADERS, timeout=8, follow_redirects=False,
                                     proxy=SCRAPE_PROXY or None) as client:
            while queue and len(seen) < max_pages:
                target=queue.pop(0)
                if target in seen: continue
                seen.add(target)
                try:
                    response=None
                    for _ in range(6):
                        await public_url(target)
                        for attempt in range(2):
                            response=await client.get(target)
                            if response.status_code not in (429,500,502,503,504) or attempt: break
                            await asyncio.sleep(.5)
                        if response.is_redirect:
                            target=urljoin(target,response.headers['location'])
                            continue
                        break
                    response.raise_for_status()
                    if 'html' not in response.headers.get('content-type','text/html'):
                        continue
                    data=parse_page(response.text[:2_000_000],str(response.url))
                    result['pages'].append({'url':str(response.url),**{k:v for k,v in data.items() if k!='links'}})
                    for k in ('emails','phones','socials','people'):
                        for value in data[k]:
                            if value not in result[k]: result[k].append(value)
                    host=(urlsplit(str(response.url)).hostname or '').removeprefix('www.')
                    discovered=[u for u in data['links'] if urlsplit(u).scheme in ('http','https') and (urlsplit(u).hostname or '').removeprefix('www.')==host and u not in seen]
                    queue=list(dict.fromkeys(discovered+queue))
                    if len(result['pages'])==1:
                        queue.extend(urljoin(str(response.url),p) for p in ('/contact','/about','/team') if urljoin(str(response.url),p) not in seen and urljoin(str(response.url),p) not in queue)
                except Exception as exc:
                    result['errors'].append({'url':target,'error':type(exc).__name__})
    try: await asyncio.wait_for(crawl(),timeout=budget)
    except asyncio.TimeoutError: result['errors'].append({'url':url,'error':'Crawl time budget reached'})
    if result['pages']: result['status']='partial' if result['errors'] else 'completed'
    result['emails'].sort(key=lambda e:(e.split('@')[-1]!=domain, e.split('@')[0] not in ('info','hello','contact','sales','enquiries','office'),e))
    return result


def apply_crawl(lead, result):
    lead.crawl_status=result['status']
    lead.website_data=json.dumps(result,ensure_ascii=False)
    if result['pages']:
        page=result['pages'][0]
        lead.website_loads=True
        lead.page_title=page['title'] or lead.page_title
        lead.meta_description=page['description'] or lead.meta_description
        lead.has_contact_form=any(p['has_contact_form'] for p in result['pages'])
        lead.source_urls='\n'.join(dict.fromkeys((lead.source_urls or '').splitlines()+[p['url'] for p in result['pages']]))
    if result['emails'] and not lead.email: lead.email=result['emails'][0]
    if result['phones'] and not lead.phone: lead.phone=normalise_phone(result['phones'][0],lead.country or '')
    if result['people'] and not lead.decision_maker_name:
        person=result['people'][0]
        lead.decision_maker_name=person['name']; lead.decision_maker_title=person['title']
        if person['email'] in result['emails']: lead.decision_maker_email=person['email']
    # Never invent a person from nearby text or assign the generic company email to them.
