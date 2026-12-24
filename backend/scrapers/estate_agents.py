"""Free indexed evidence for real estate research. Never request directory pages."""
import asyncio
import re
from urllib.parse import urlsplit, parse_qs


def is_agency(lead):
    return bool(re.search(r'\b(?:real\s*estate|realtors?|realty|(?:estate|lettings?) agen(?:ts?|c(?:y|ies)))\b',
                          f'{lead.category} {lead.business_name}', re.I))


def clean_url(value):
    try:
        parts = urlsplit(value or '')
        if parts.hostname in {'duckduckgo.com', 'html.duckduckgo.com'} or parts.path == '/l/':
            parts = urlsplit(parse_qs(parts.query).get('uddg', [''])[0])
        if parts.scheme in ('http', 'https') and parts.hostname:
            return parts._replace(fragment='').geturl()
    except ValueError:
        pass
    return ''


def profile_name(item):
    parts = urlsplit(item['url'])
    if parts.hostname not in ('www.realtor.com', 'realtor.com'):
        return ''
    if not re.fullmatch(r'/realestateagents/[^/]*_[0-9a-f]{16,}/?', parts.path, re.I):
        return ''
    name = re.split(r'\s+[-–|]\s+|,', item.get('title') or '')[0].strip()
    return name if re.fullmatch(r"[^\W\d_][\w.'’-]*(?: +[^\W\d_][\w.'’-]*){1,4}", name) else ''


async def search_agents(searcher, city, country, business=''):
    us = (country or '').strip().lower() in {'us', 'usa', 'u.s.', 'united states', 'united states of america'}
    scope = f'"{business}" {city or ""}'.strip() if business else city
    queries = [f'{scope} {country or ""} ("managing broker" OR "owner" OR "director") real estate']
    if us:
        queries.append(f'site:realtor.com/realestateagents/ {scope} "Real Estate Agent"')
    else:
        queries.append(f'{scope} {country or ""} "estate agents" "meet the team"')

    async def lookup(query):
        try:
            return await asyncio.wait_for(searcher(query, 10), timeout=22)
        except Exception as exc:
            return {'errors': [{'error': type(exc).__name__}]}

    results, errors, seen = [], [], set()
    for response in await asyncio.gather(*(lookup(q) for q in queries)):
        errors.extend(response.get('errors', []))
        for item in response.get('results', []):
            url = clean_url(item.get('url'))
            if not url or url in seen:
                continue
            seen.add(url)
            item = dict(item, url=url)
            name = profile_name(item)
            if name:
                item['agent_candidate'] = name
            results.append(item)
    return {'provider': 'public_search', 'results': results, 'errors': errors}


def match_manager(lead, results):
    """Require the agency and a named leadership role in the same result."""
    if lead.decision_maker_name:
        return
    company = (lead.business_name or '').strip().casefold()
    for item in results:
        title = item.get('title') or ''
        if not company or not re.search(r'(?<!\w)' + re.escape(company) + r'(?!\w)', title.casefold()):
            continue
        match = re.match(r"^([^\W\d_][\w.'’-]*(?: +[^\W\d_][\w.'’-]*){1,4})\s*[-–|,]\s*"
                         r"(managing broker|broker[ /-]owner|owner|founder|managing director|director|principal broker|CEO)\b",
                         title, re.I)
        if not match or match[1].casefold() == company:
            continue
        if re.search(r'\b(?:realty|agency|agents?|estate|team|brokers?|realtors?)\b', match[1], re.I):
            continue
        lead.decision_maker_name, lead.decision_maker_title = match.groups()
        parts = urlsplit(item['url'])
        if parts.hostname in ('linkedin.com', 'www.linkedin.com', 'uk.linkedin.com') and parts.path.startswith('/in/'):
            lead.linkedin_profile = item['url']
        return item['url']


if __name__ == '__main__':
    import argparse
    import json
    from scrapers.providers import public_search

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('city')
    parser.add_argument('--country', default='US')
    parser.add_argument('--agency', default='')
    args = parser.parse_args()
    print(json.dumps(asyncio.run(search_agents(public_search, args.city, args.country, args.agency)), indent=2))
