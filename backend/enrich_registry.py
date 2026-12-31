"""Resumable, research-only enrichment. Retain public names and roles, never officer addresses."""
import argparse
import asyncio
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import os

from bs4 import BeautifulSoup
import httpx
from research.company_registry import BASE,parse_officers
from research.qualification import norm
from research.safeguards import fresh

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'outputs/UK_1700_discovery.csv'
OUT=ROOT/'outputs/UK_enrichment'
AGENT='LeadGen-AI public company verification/1.0'


def inputs(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.DictReader(f))
    ids=[r['Registration Number'] for r in rows]
    if len(ids)!=len(set(ids)) or any(not re.fullmatch('[A-Z0-9]{8}',i) for i in ids):
        raise ValueError('Unique UK registration numbers required')
    return rows


def observed():
    return datetime.now(timezone.utc).isoformat()


def read_cache(path):
    if not path.exists():return {}
    records={}
    for line in path.read_text(encoding='utf8').splitlines():
        if not line:continue
        item=json.loads(line)
        if fresh(item['at'],7):records[item['id']]=item
    return records


def officer_data(row,html):
    doc=BeautifulSoup(html,'lxml')
    heading=doc.select_one('h1')
    if not heading or norm(heading.get_text(' ',strip=True))!=norm(row['Company Name']):
        return 'name_mismatch',[]
    number=row['Registration Number']
    if not any('/company/'+number in a['href'].split('?')[0] for a in doc.select('a[href]')):
        return 'number_unconfirmed',[]
    people=parse_officers(html)
    unique={}
    for person in people:
        if not re.search(r'\b(?:PLC|COMPANY|INC|TRUSTEES|CORPORATION|NOMINEE|GMBH|LP)\b',person['name'],re.I):
            unique[(person['name'],person['title'])]=person
    if unique:return 'active_officers',list(unique.values())
    return 'no_individual_found' if doc.select_one('[id^="officer-name-"]') else 'no_officer_data',[]


API='https://api.company-information.service.gov.uk'


def active_api_people(items):
    titles={'director':'Director','llp-member':'LLP Member','llp-designated-member':'LLP Designated Member'}
    result=[]
    for item in items:
        role=item.get('officer_role')
        if role not in titles or item.get('resigned_on'):continue
        name=item.get('name','').strip()
        if ',' in name:
            last,first=name.split(',',1)
            name=first.strip()+' '+last.title()
        if len(name.split())<2 or re.search(r'\b(?:LTD|LIMITED|LLP|PLC|GMBH|NOMINEES|SECRETARIES)\b',name,re.I):continue
        person=dict(name=name,title=titles[role])
        if person not in result:result.append(person)
    return result


async def run(rows,out):
    """The optional authenticated public API is the only live officer source on refresh."""
    key=os.getenv('COMPANIES_HOUSE_API_KEY','').strip()
    if not key:return
    out.mkdir(exist_ok=True,parents=True)
    path=out/'officers.jsonl'
    cache=read_cache(path)
    async with httpx.AsyncClient(auth=(key,''),timeout=15,follow_redirects=False,headers={'User-Agent':AGENT}) as client:
        with path.open('a',encoding='utf8') as f:
            for row in rows:
                number=row['Registration Number']
                old=cache.get(number,{})
                if old.get('name')==row['Company Name'] and old['status'] in ('active_officers','no_individual_found'):continue
                url=API+'/company/'+number
                await asyncio.sleep(.7)
                response=await client.get(url)
                if response.status_code in (401,403,429):break
                if response.status_code!=200:continue
                profile=response.json()
                if (profile.get('company_status')!='active' or profile.get('company_number')!=number
                        or norm(profile.get('company_name'))!=norm(row['Company Name'])):continue
                await asyncio.sleep(.7)
                response=await client.get(url+'/officers',params={'register_view':'false','items_per_page':100,'order_by':'appointed_on'})
                if response.status_code in (401,403,429):break
                if response.status_code!=200:continue
                people=active_api_people(response.json().get('items',[]))
                status='active_officers' if people else 'no_individual_found'
                f.write(json.dumps(dict(id=number,name=row['Company Name'],url=url+'/officers',at=observed(),status=status,people=people))+'\n')
                f.flush()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=SOURCE)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    asyncio.run(run(inputs(args.input),args.out))
