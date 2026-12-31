"""Local-only UK shortlist results, separate from both caller releases and the public frontend."""
import asyncio
import csv
import io
import re
import json
import threading

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from enrich_batch import research
from enrich_registry import OUT, SOURCE, inputs
from database import SessionLocal
from research.uk_sources import RULES
from research.website_batch import seed, saved_keys
from research.qualification import exclusion_keys
from research.safeguards import fresh


def local(request: Request):
    loopback={'127.0.0.1','::1','localhost'}
    if not request.client or request.client.host not in loopback or request.url.hostname not in loopback:
        raise HTTPException(403,'Open LeadGen on localhost')
    origin=request.headers.get('origin')
    if (origin and origin!=str(request.base_url).rstrip('/')) or request.headers.get('sec-fetch-site','same-origin') not in ('same-origin','none'):
        raise HTTPException(403,'Use this LeadGen workspace')
    if request.method=='POST' and (not origin or request.headers.get('x-leadgen')!='shortlist'):
        raise HTTPException(403,'Confirm this request in LeadGen')


router=APIRouter(prefix='/api/uk-research',tags=['UK shortlist'],dependencies=[Depends(local)])
lock=threading.Lock()
error=''
FILES={'review':'Review_first.csv','all':'Companies.csv','coverage':'Coverage.csv','niches':'By_niche.zip'}


@router.get('/status')
def status():
    summary=OUT/'summary.json'
    report=json.loads(summary.read_text(encoding='utf8')) if summary.exists() and not lock.locked() else {}
    return JSONResponse(dict(report=report,running=lock.locked(),available=SOURCE.is_file(),error=error),headers={'Cache-Control':'no-store'})


@router.get('/download/{item}')
def download(item:str):
    if lock.locked():raise HTTPException(409,'Report being refreshed')
    if item not in FILES or not (OUT/'summary.json').exists() or not (OUT/FILES[item]).is_file():
        raise HTTPException(404,'Report unavailable')
    return FileResponse(OUT/FILES[item],filename=FILES[item],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


def candidate_seeds(rows,niche,known):
    """Identity-confirmed official company websites for operator review only.
    No contact claims, no permission attestation, no job start."""
    result=[];seen=set(known)
    for row in rows:
        if row.get('Niche')!=niche or row.get('Website evidence') not in ('registration_and_name','legal_name_and_postcode') or not fresh(row.get('Website checked UTC'),30):continue
        try:r=seed(row.get('Company Name',''),row.get('Company Website',''))
        except (ValueError,TypeError):continue
        if r['name'].lstrip().startswith(('=','+','-','@')):continue
        keys=exclusion_keys(r['name'],r['website'],'','UK')
        if keys&seen:continue
        seen.update(keys);result.append([r['name'],r['website']])
    return result


@router.get('/seeds')
def shortlist_seeds(niche:str):
    if niche not in RULES:raise HTTPException(400,'Select a UK niche')
    if lock.locked():raise HTTPException(409,'Report being refreshed')
    path=OUT/'Companies.csv'
    if not path.is_file() or not (OUT/'summary.json').is_file():raise HTTPException(404,'Report unavailable')
    with SessionLocal() as db:known=saved_keys(db)
    with path.open(encoding='utf-8-sig',newline='') as f:rows=candidate_seeds(csv.DictReader(f),niche,known)
    out=io.StringIO();writer=csv.writer(out);writer.writerow(['Company Name','Company Website']);writer.writerows(rows)
    fn=re.sub(r'[^A-Za-z0-9]+','_',niche).strip('_')+'_review_website_candidates.csv'
    return Response(out.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="{fn}"','Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-LeadGen-Seed-Count':str(len(rows))})

def refresh():
    global error
    try:
        asyncio.run(research(inputs(SOURCE),OUT))
    except Exception as exc:
        error='Refresh stopped ('+type(exc).__name__+'). Check the UK shortlist and public source availability.'
    finally:
        lock.release()


@router.post('/refresh')
def start(background_tasks:BackgroundTasks):
    global error
    if not SOURCE.exists():raise HTTPException(404,'Missing UK shortlist')
    if not lock.acquire(blocking=False):raise HTTPException(409,'Already running')
    error=''
    background_tasks.add_task(refresh)
    return {'started':True}
