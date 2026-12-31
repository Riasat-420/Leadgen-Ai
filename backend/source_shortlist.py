"""Generate UK discovery-only review files from one official Companies House monthly part."""
import argparse
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import random
import re
import sqlite3
import zipfile

import httpx
from research.uk_sources import RULES, matches
from research.qualification import company_key, exclusion_keys

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://download.companieshouse.gov.uk/'


def known_names():
    with sqlite3.connect((ROOT/'backend/leadgen.db').as_uri()+'?mode=ro', uri=True) as db:
        keys = set()
        for name, in db.execute('select business_name from leads'):
            keys.update(exclusion_keys(name, '', ''))
        for value, in db.execute("select value from settings where key in ('tracker_current_keys','tracker_exclusion_keys_v2','prior_batch_exclusion_keys_v6')"):
            keys.update(json.loads(value))
        keys.update(k for k, in db.execute('select key from caller_deliveries'))
        return keys


def shortlist(stream, count, known):
    rows = csv.reader(stream, skipinitialspace=True)
    fields = [col.strip() for col in next(rows)]
    name, number, status, accounts, origin = [fields.index(k) for k in (
        'CompanyName','CompanyNumber','CompanyStatus','Accounts.AccountCategory','CountryOfOrigin')]
    sic = [fields.index('SICCode.SicText_'+str(i)) for i in range(1,5)]
    allowed = set(' '.join(rule[0] for rule in RULES.values()).split())
    pools = {category: [] for category in RULES}
    for row in rows:
        if len(row)!=len(fields) or row[status]!='Active' or row[accounts].upper() in ('DORMANT','NO ACCOUNTS FILED'):
            continue
        if row[origin].upper() not in ('UNITED KINGDOM','ENGLAND','WALES','SCOTLAND','NORTHERN IRELAND'):
            continue
        codes = {row[i][:5] for i in sic} & allowed
        if not codes:
            continue
        label, reg = row[name].strip(), row[number].strip()
        if not re.fullmatch('[A-Z0-9]{8}',reg) or not re.match('[A-Z0-9]',label) or len(company_key(label))<4:
            continue
        for category, code in matches(label,codes):
            pools[category].append((label,reg,code))
    result = {}
    rng = random.Random(20261231)
    seen = set()
    for category, pool in sorted(pools.items(),key=lambda p:len(p[1])):
        rng.shuffle(pool)
        out = result[category] = []
        for label,reg,code in pool:
            keys = exclusion_keys(label,'','')
            if reg in seen or keys & known:
                continue
            seen.add(reg)
            known.update(keys)
            out.append([label,'',reg,code,'https://find-and-update.company-information.service.gov.uk/company/'+reg])
            if len(out)>=count:
                break
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--part',type=int,default=4)
    parser.add_argument('--count',type=int,default=100,choices=range(1,501),metavar='1-500')
    args = parser.parse_args()
    known = known_names()
    with httpx.Client(timeout=120) as client:
        page = client.get(BASE+'en_output.html').raise_for_status().text
        file = max(re.findall(r'BasicCompanyData-\d{4}-\d\d-\d\d-part'+str(args.part)+r'_\d+\.zip',page))
        data = client.get(BASE+file).raise_for_status().content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        item, = z.infolist()
        if item.file_size>900_000_000 or not item.filename.lower().endswith('.csv'):
            raise ValueError('Unexpected bulk file format')
        with io.TextIOWrapper(z.open(item),encoding='utf-8-sig',errors='replace') as stream:
            result = shortlist(stream,args.count,known)
    folder = ROOT/'outputs'/('uk_sources_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S'))
    folder.mkdir(parents=True)
    for category, rows in result.items():
        with (folder/(category+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['Company Name','Company Website','Registration Number','SIC','Register URL','Source','Status'])
            writer.writerows(r+[BASE+file,'Discovery only - verify trading activity, website and permission'] for r in rows)
    print(folder)
    print(file,{k:len(v) for k,v in result.items()})


if __name__=='__main__':
    main()
