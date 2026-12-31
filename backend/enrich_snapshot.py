"""Read the published bulk PSC data one part at a time. Retain only matched business roles."""
import argparse
import io
import json
from pathlib import Path
import re
import zipfile

import httpx
from enrich_registry import OUT,SOURCE,inputs,observed

BASE='https://download.companieshouse.gov.uk/'
PAGE=BASE+'en_pscdata.html'
NUMBER=re.compile(rb'"company_number"\s*:\s*"([0-9A-Z]{8})"')
KINDS={'individual-person-with-significant-control','individual-beneficial-owner'}


def active_person(data):
    if data.get('kind') not in KINDS or data.get('ceased_on') or data.get('ceased') or not data.get('notified_on'):
        return None
    parts=data.get('name_elements') or {}
    name=' '.join(str(parts.get(k) or '').strip() for k in ('forename','surname')).strip()
    if not parts.get('forename') or not parts.get('surname'):
        name=re.sub(r'^(?:(?:Mrs?|Ms|Miss|Sir|Dr|Prof|Dame)\.?\s+)+','',data.get('name') or '',flags=re.I)
    name=' '.join(name.split())
    if len(name.split())<2 or re.search(r'\b(?:LTD|PLC|LIMITED|REDACTED|PROTECTED|UNKNOWN)\b',name,re.I):return None
    return name


def extract(stream,ids):
    records={}
    for line in stream:
        match=NUMBER.search(line,0,160)
        if not match or match[1] not in ids:continue
        item=json.loads(line)
        reg=item['company_number']
        if reg.encode() not in ids:continue
        data=item['data']
        record=records.setdefault(reg,dict(people=[],kinds=[]))
        person=active_person(data)
        if person:
            if person not in record['people']:record['people'].append(person)
        elif not data.get('ceased_on') and not data.get('ceased'):
            kind=data.get('kind','other')
            if kind not in record['kinds']:record['kinds'].append(kind)
    return records


def run(rows,out):
    ids={r['Registration Number'].encode() for r in rows}
    folder=out/'psc'
    folder.mkdir(parents=True,exist_ok=True)
    with httpx.Client(timeout=120) as c:
        page=c.get(PAGE).raise_for_status().text
        matches=re.findall(r'psc-snapshot-(\d{4}-\d\d-\d\d)_(\d+)of(\d+)\.zip',page)
        date=max(d for d,_,_ in matches)
        count=max(int(k) for d,_,k in matches if d==date)
        files={int(i) for d,i,k in matches if d==date and int(k)==count}
        if files!=set(range(1,count+1)):raise ValueError('Incomplete snapshot listing')
        import hashlib
        revision=hashlib.sha256(b','.join(sorted(ids))).hexdigest()
        for i in sorted(files):
            file=f'psc-snapshot-{date}_{i}of{count}.zip'
            path=folder/(file+'.json')
            if path.exists() and json.loads(path.read_text())['revision']==revision:continue
            with io.BytesIO() as buf:
                with c.stream('GET',BASE+file) as response:
                    response.raise_for_status()
                    for chunk in response.iter_bytes(131072):
                        buf.write(chunk)
                        if buf.tell()>160000000:raise ValueError('Unexpected size')
                with zipfile.ZipFile(buf) as z:
                    item,=z.infolist()
                    if item.file_size>1200000000:raise ValueError('Unexpected file')
                    with z.open(item) as stream:
                        records=extract(stream,ids)
            tmp=path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(at=observed(),records=records,source=BASE+file,revision=revision)),encoding='utf8')
            tmp.replace(path)
            print(i,count,len(records),flush=True)
    combined={}
    for i in sorted(files):
        part=json.loads((folder/f'psc-snapshot-{date}_{i}of{count}.zip.json').read_text())
        for reg,info in part['records'].items():
            current=combined.setdefault(reg,dict(people=[],kinds=[],sources=[]))
            for k in ('people','kinds'):
                current[k].extend(x for x in info[k] if x not in current[k])
            current['sources'].append(part['source'])
    (out/'control_snapshot.json').write_text(json.dumps(dict(date=date,at=observed(),records=combined,revision=revision)),encoding='utf8')
    print(len(combined),'records',sum(bool(r['people']) for r in combined.values()),'individual matches')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=SOURCE)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    run(inputs(args.input),args.out)
