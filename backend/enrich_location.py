"""Retain only a comparison digest of the registered postcode for shortlisted companies."""
import csv
import hashlib
import io
import json
import re
import zipfile

import httpx
from enrich_registry import inputs, SOURCE, OUT


def digest(reg,postcode):
    return hashlib.sha256((reg+'|'+re.sub(r'\s+','',postcode.upper())).encode()).hexdigest()


def run(rows,out):
    refs={}
    for url in sorted(set(r['Source'] for r in rows)):
        if not re.fullmatch(r'https://download\.companieshouse\.gov\.uk/BasicCompanyData-\d{4}-\d\d-\d\d-part\d+_\d+\.zip',url):
            raise ValueError('Expected the official company snapshot URL')
        target={r['Registration Number']:r['Company Name'] for r in rows if r['Source']==url}
        data=httpx.get(url,timeout=120).raise_for_status().content
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            item,=z.infolist()
            if item.file_size>900000000:raise ValueError('Unexpected snapshot')
            with io.TextIOWrapper(z.open(item),encoding='utf-8-sig',errors='replace') as stream:
                reader=csv.reader(stream,skipinitialspace=True)
                fields=[h.strip() for h in next(reader)]
                number,name,pc=[fields.index(h) for h in ('CompanyNumber','CompanyName','RegAddress.PostCode')]
                for row in reader:
                    if len(row)!=len(fields):continue
                    n=row[number].strip()
                    if n in target and target[n]==row[name].strip() and row[pc].strip():
                        refs[n]=digest(n,row[pc])
    out.mkdir(parents=True,exist_ok=True)
    (out/'location.json').write_text(json.dumps(refs),encoding='utf8')
    print(len(refs),'registered postcode comparisons available')


if __name__=='__main__':
    run(inputs(SOURCE),OUT)
