"""Batch matching and evidence-based, unscreened role research. No lead or tracker writes."""
import argparse
import asyncio
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile,ZIP_DEFLATED

from enrich_registry import inputs, observed, read_cache, SOURCE, OUT, BASE
from enrich_control import person_key
from enrich_sites import CONFIRMED
from research.uk_sources import RULES
from research.safeguards import fresh, permitted_url
from research.qualification import host
from research.niche_profiles import get_profile


def website(record):
    candidates=record['results']
    valid=[v for v in candidates if v['status'] in CONFIRMED]
    selected=''
    sources=''
    if len(valid)==1:
        match=valid[0]
        sources=' | '.join(match['sources'])
        selected='https://'+match['domain']
        if not all(permitted_url(url) and host(url)==match['domain'] and url.startswith('https://') for url in match['sources']):
            return 'source_hold','',''
        return match['status'],selected,sources
    if len(valid)>1:return 'multiple_matches','',''
    reasons={v['status'] for v in candidates}
    for status in ('number_only','name_only','conflicting_registration','terms_hold','no_identity_proof'):
        if status in reasons:return status,'',''
    if not candidates:return 'no_candidate','',''
    if reasons=={'dns_unresolved'}:return 'unresolved_dns','',''
    return 'access_or_retrieval_gap','',''


def safe(value):
    s=str(value)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s


def write(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:writer.writerow({k:safe(v) for k,v in row.items()})


def report(rows,out):
    officers=read_cache(out/'officers.jsonl')
    live=read_cache(out/'control.jsonl')
    sites=read_cache(out/'sites.jsonl')
    extra=read_cache(out/'alternative_sites.jsonl')
    snapshot=json.loads((out/'control_snapshot.json').read_text(encoding='utf8'))
    revision=hashlib.sha256(b','.join(sorted(r['Registration Number'].encode() for r in rows))).hexdigest()
    if snapshot['revision']!=revision or not fresh(snapshot['at'],7):raise ValueError('Refresh the matching control snapshot')
    data=[]
    summary={}
    owners=Counter()
    included={row['Registration Number'] for row in rows}
    for reg,entry in sites.items():
        if reg not in included:continue
        if extra.get(reg,{}).get('name')==entry['name']:
            entry=dict(entry,results=entry['results']+extra[reg]['results'])
        url=website(entry)[1]
        if url:owners[url]+=1
    for row in rows:
        n=row['Registration Number']
        category=row['Niche']
        if category not in RULES:raise ValueError('Unrecognised UK niche')
        if sites.get(n,{}).get('name')!=row['Company Name']:raise ValueError('Website checks incomplete')
        site=sites[n]
        if extra.get(n,{}).get('name')==row['Company Name']:
            site=dict(site,results=site['results']+extra[n]['results'],at=max(site['at'],extra[n]['at']))
        status,url,evidence=website(site)
        if url and owners[url]>1:status,url,evidence='shared_domain','',''
        officer=officers.get(n,{})
        if officer.get('name')!=row['Company Name']:officer={}
        control=snapshot['records'].get(n,{})
        psc=control.get('people',[])
        director=officer.get('people',[])
        overlap=[p['name'] for p in director if person_key(p['name']) in {person_key(x) for x in psc}]
        check=live.get(n,{})
        if not officer or check.get('officer_at')!=officer['at']:check={}
        overlap=list(dict.fromkeys(overlap+[name for name in check.get('names',[]) if name in {p['name'] for p in director}]))
        names=psc or director
        stats=summary.setdefault(category,Counter())
        stats['companies']+=1
        stats['sites']+=int(bool(url))
        stats['registration']+=int(status=='registration_and_name')
        stats['postcode']+=int(status=='legal_name_and_postcode')
        stats['name_only']+=int(status=='name_only')
        stats['officer_checks']+=int(bool(officer))
        stats['officers']+=int(bool(director))
        stats['psc']+=int(bool(psc))
        stats['named']+=int(bool(names))
        stats['both']+=int(bool(names and url))
        stats['both_roles_and_site']+=int(bool(overlap and url))
        suggestions=[v['domain'] for v in site['results'] if v['status'] in ('name_only','number_only')]
        data.append({'Niche':category,'Company Name':row['Company Name'],'Registration Number':n,
                     'Company Website':url,'Website evidence':status,
                     'Active directors or LLP members':' | '.join(p['name']+' ('+p['title']+')' for p in director),
                     'Active individuals with significant control':' | '.join(psc),
                     'Officer and controller name overlap':' | '.join(overlap),
                     'Review status':('Check role and website rights' if url and names else
                                      'Find a named decision-maker' if url else 'Verify company website' if names else 'Unresolved'),
                     'Website sources':evidence,'Unconfirmed domains':' | '.join(suggestions),
                     'Website checked UTC':site['at'],
                     'Officer lookup':officer.get('status','not_checked'),
                     'Officer source':officer.get('url',''),'Officer checked UTC':officer.get('at',''),
                     'Control page checked UTC':check.get('at',''),
                     'Control result':('individual' if psc else 'other entry' if control else 'no match in snapshot'),
                     'Control snapshot date':snapshot['date'],
                     'Control record':BASE+'/company/'+n+'/persons-with-significant-control',
                     'Snapshot parts':' | '.join(u.rsplit('/',1)[-1] for u in control.get('sources',[])),
                     'SIC':row.get('SIC',''),'Use':'Research only - unscreened',
                     'Domain check outcomes':' | '.join(v['domain']+' '+v['status'] for v in site['results'])})
    counts=Counter(r['Company Website'] for r in data if r['Company Website'])
    if any(c>1 for c in counts.values()):raise ValueError('A domain matches multiple registrations. Review before export.')
    both=[r for r in data if r['Company Website'] and (r['Active directors or LLP members'] or r['Active individuals with significant control'])]
    both.sort(key=lambda x:(not x['Officer and controller name overlap'],x['Website evidence']!='registration_and_name',x['Niche']))
    total=sum(summary.values(),Counter())
    metrics=[{'Niche':k,**dict(v)} for k,v in summary.items()]+[{'Niche':'Total',**{k:total[k] for k in next(iter(summary.values()))}}]
    write(out/'Companies.csv',data)
    write(out/'Coverage.csv',metrics)
    if both:write(out/'Review_first.csv',both)
    else:(out/'Review_first.csv').write_text((out/'Companies.csv').read_text(encoding='utf-8-sig').splitlines()[0]+'\n',encoding='utf-8-sig')
    with ZipFile(out/'By_niche.zip','w',ZIP_DEFLATED) as bundle:
        for category in summary:
            p=out/(category+'.csv')
            write(p,[r for r in data if r['Niche']==category])
            bundle.write(p,p.name)
    results={'at':observed(),'snapshot':snapshot['date'],'total':dict(total),'groups':summary}
    tmp=out/'summary.tmp'
    tmp.write_text(json.dumps(results,indent=2),encoding='utf8')
    tmp.replace(out/'summary.json')
    print(dict(total))
    return results


async def research(rows,out):
    from enrich_registry import run as officer_lookup
    from enrich_location import run as locations
    from enrich_sites import run as match_sites, expand
    from enrich_snapshot import run as controls
    if not rows or any(row['Niche'] not in RULES or not get_profile(row['Niche']).get('enabled',True) for row in rows):raise ValueError('Choose supported UK niches')
    if all(row.get('Source') for row in rows):
        await asyncio.to_thread(locations,rows,out)
    async def websites():
        await match_sites(rows,out)
        await expand(rows,out)
    await asyncio.gather(websites(),asyncio.to_thread(controls,rows,out),officer_lookup(rows,out))
    return report(rows,out)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=SOURCE)
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--report-only',action='store_true')
    args=parser.parse_args()
    batch=inputs(args.input)
    if args.report_only:report(batch,args.out)
    else:asyncio.run(research(batch,args.out))
