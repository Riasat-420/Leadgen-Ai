"""Check active officer names against active PSC entries only on identity-matched companies."""
import re

from bs4 import BeautifulSoup
from research.qualification import norm


def person_key(name):
    return re.sub(r'^(?:(?:mrs?|miss|ms|dr|professor|sir|dame|prof|rev|mx) )+','',norm(name))


def crosscheck(row,people,html):
    doc=BeautifulSoup(html,'lxml')
    heading=doc.select_one('h1')
    if not heading or norm(heading.get_text(' ',strip=True))!=norm(row['Company Name']):
        return 'unverified_company',[]
    n=row['Registration Number']
    if not any('/company/'+n in a['href'].split('?')[0] for a in doc.select('a[href]')):
        return 'unverified_company',[]
    active=set()
    for field in doc.select('[id^="psc-name-"]'):
        suffix=field['id'].removeprefix('psc-name-')
        status=doc.find(id='psc-status-tag-'+suffix)
        if status and norm(status.get_text(' ',strip=True))=='active':
            active.add(person_key(field.get_text(' ',strip=True)))
    matched=[p['name'] for p in people if person_key(p['name']) in active]
    return ('active_name_match' if matched else 'no_exact_active_match'),matched
