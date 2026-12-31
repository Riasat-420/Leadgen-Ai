"""Screening and explicit, idempotent local delivery. Never writes to the online tracker."""
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import threading
from collections import Counter

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, UploadFile, Request
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import Lead, ScrapeJob, Setting, get_db, CallerDelivery
from research import website_batch as batch
from research.uk_sources import RULES
from research.caller_policy import decide, identity_keys, VERSION
from research.dashboard_quality import parse_checks
from research.niche_profiles import get_profile
from research.qualification import phone
from research.safeguards import fresh
from verification_xlsx import workbook

def same_origin(request:Request):
    origin=request.headers.get('origin')
    if origin and origin!=str(request.base_url).rstrip('/'):
        raise HTTPException(403,'Use the local LeadGen workspace for caller research')


router = APIRouter(prefix='/api/callers', tags=['caller batches'],dependencies=[Depends(same_origin)])
delivery_lock = threading.Lock()
SCREEN = ['Reference','Phone','TPS','CTPS','Internal','Reviewed','CheckedAt']
HEADERS = ['Company Name','Company Website','Business Email','Business Phone','Decision-maker Name',
           'Decision-maker Job Title','Decision-maker Email','Decision-maker Phone','Caller Name',
           'Remarks','LinkedIn Profile','Note','Hiring Status','Tier','Reference']


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def read_csv(file, required):
    raw = file.file.read(2_000_001)
    if len(raw)>2_000_000:
        raise HTTPException(400,'CSV exceeds 2 MB')
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')),strict=True)
        if not reader.fieldnames or not set(required).issubset(reader.fieldnames) or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise HTTPException(400,'Expected unique CSV columns including '+', '.join(required))
        rows = list(reader)
        if not 1<=len(rows)<=2500 or any(None in row or any(row[k] is None for k in required) for row in rows):
            raise HTTPException(400,'Use 1 to 2,500 complete CSV rows')
        return rows
    except (UnicodeError,csv.Error):
        raise HTTPException(400,'Use a valid UTF-8 CSV')


@router.post('/start')
def start(file:UploadFile, background_tasks:BackgroundTasks, category:str=Form(...),
          limit:int=Form(...,ge=1,le=200), approved:bool=Form(False), db:Session=Depends(get_db)):
    profile=get_profile(category)
    if profile['name'] not in RULES or not profile.get('enabled',True):
        raise HTTPException(400,'Choose an enabled UK niche with a source policy')
    if not approved:
        raise HTTPException(400,'Only use websites authorised for commercial automated research and evidence retention')
    rows=read_csv(file,['Company Name','Company Website'])
    try:
        seeds=[batch.seed(r['Company Name'],r['Company Website']) for r in rows]
    except ValueError:
        raise HTTPException(400,'Every row needs a name and a permitted HTTPS company website without query parameters')
    with delivery_lock:
        if db.query(ScrapeJob.id).filter(ScrapeJob.status.in_(['running','pending','paused'])).first():
            raise HTTPException(409,'Finish or cancel the active research job before starting a website batch')
        payload=dict(provider=batch.PROVIDER,mode='caller',paid=False,limit=limit,seeds=seeds,
                     approved_at=datetime.now(timezone.utc).isoformat(),cursor=0,policy=VERSION)
        job=ScrapeJob(category=profile['name'],country='UK',city='UK',query='[Approved websites] '+profile['name'],
                      status='pending',task_payload=json.dumps(payload))
        db.add(job)
        db.commit()
        job_id=job.id
    background_tasks.add_task(batch.run,job_id)
    return {'job_id':job_id,'mode':'caller','input_rows':len(rows)}


def candidates(db,job_id):
    job=db.get(ScrapeJob,job_id)
    if not job or job.status!='completed':
        raise HTTPException(409,'Select a completed batch')
    if json.loads(job.task_payload or '{}').get('provider')!=batch.PROVIDER:
        raise HTTPException(409,'Caller release requires a completed Approved websites batch')
    blocked=batch.saved_keys(db,omit_job=job_id,delivery_except=job_id)
    records=[]
    reasons=Counter()
    for lead in db.query(Lead).filter_by(scrape_job_id=job_id).order_by(Lead.id):
        checks=parse_checks(lead)
        decision=decide(lead,checks)
        if not decision.eligible:
            reasons[decision.reason]+=1
            continue
        keys=identity_keys(lead)
        if keys & blocked:
            reasons['known_or_duplicate']+=1
            continue
        blocked.update(keys)
        reference=digest([VERSION,job_id,lead.id,lead.business_name,lead.website,lead.category,
                          decision.tier,checks['contact_evidence'],checks.get('fit'),checks.get('fit_evidence'),checks.get('direct_search')])[:24]
        records.append((reference,lead,decision,checks,keys))
    return job,records,reasons


def snapshot(db,required=False):
    row=db.get(Setting,'tracker_exclusion_metadata_v5')
    meta=json.loads(row.value) if row else {}
    current=db.get(Setting,'tracker_current_keys')
    keys=json.loads(current.value) if current else []
    ok=bool(keys and meta.get('snapshot_id')==digest(keys) and fresh(meta.get('imported_at'),1/24))
    if required and not ok:
        raise HTTPException(409,'Upload a fresh full tracker snapshot in Discover Leads within one hour of release')
    return meta.get('snapshot_id') if ok else None


@router.get('/{job_id}/preview')
def preview(job_id:int,db:Session=Depends(get_db)):
    job,records,reasons=candidates(db,job_id)
    data=json.loads(job.task_payload or '{}')
    return dict(policy=VERSION,ready_for_screening=len(records),target=data.get('limit'),
                tiers=Counter(r[2].tier for r in records),excluded=reasons,
                tracker_current=bool(snapshot(db)),delivered=data.get('delivery',{}).get('count',0))


def evidence_rows(ref,decision,checks):
    for k in decision.fields:
        item=checks['contact_evidence'][k]
        yield [ref,k,item['value'],item['source_url'],item['checked_at'],item.get('excerpt',''),item['basis']]
    for k,item in checks.get('fit_evidence',{}).items():
        yield [ref,k,item['value'],item['source_url'],item['checked_at'],item['excerpt'],'official_website']


EVIDENCE=['Reference','Field','Value','Source','Checked at','Evidence','Method']


@router.get('/{job_id}/review.xlsx')
def review(job_id:int,db:Session=Depends(get_db)):
    _,records,reasons=candidates(db,job_id)
    review_rows=[['Reference','Company','Website','Person','Role','Tier','Phone numbers to screen']]
    audit=[EVIDENCE]
    for ref,lead,decision,checks,_ in records:
        review_rows.append([ref,lead.business_name,lead.website,lead.decision_maker_name,
                           lead.decision_maker_title,decision.tier,' / '.join(decision.phones)])
        audit.extend(evidence_rows(ref,decision,checks))
    exclusions=[['Exclusion reason','Count']]+[[key,str(count)] for key,count in reasons.items()]
    return Response(workbook([('Unscreened - do not call',review_rows),('Evidence',audit),('Exclusions',exclusions)]),
                    media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition':f'attachment; filename=unscreened_review_{job_id}.xlsx',
                             'Cache-Control':'no-store'})


@router.get('/{job_id}/screening.csv')
def screening(job_id:int,db:Session=Depends(get_db)):
    _,records,_=candidates(db,job_id)
    out=io.StringIO()
    writer=csv.writer(out)
    writer.writerow(SCREEN)
    for ref,_,decision,_,_ in records:
        for number in decision.phones:
            writer.writerow([ref,number,'','','','',''])
    return Response(out.getvalue(),media_type='text/csv',headers={
        'Content-Disposition':f'attachment; filename=screening_only_{job_id}.csv','Cache-Control':'no-store'})


def clearance(file):
    cleared={}
    known=set()
    for row in read_csv(file,SCREEN):
        number=phone(row['Phone'],'UK')
        ref=row['Reference'].strip()
        if not number or not ref or number in known:
            raise HTTPException(400,'Each screening result needs a unique UK phone and a reference')
        known.add(number)
        if (all(row[k].strip().lower()=='clear' for k in ('TPS','CTPS','Internal'))
                and row['Reviewed'].strip().lower()=='yes' and fresh(row['CheckedAt'].strip(),1)):
            cleared[ref,number]=row['CheckedAt'].strip()
    return cleared


@router.post('/{job_id}/release')
def release(job_id:int,file:UploadFile,confirmed:bool=Form(False),db:Session=Depends(get_db)):
    if not confirmed:
        raise HTTPException(400,'Confirm tracker completeness, source rights and screening before release')
    clear=clearance(file)
    with delivery_lock:
        # Take the SQLite writer reservation before reading eligibility or exclusions.
        if db.get_bind().dialect.name=='sqlite':
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        version=snapshot(db,required=True)
        job,records,_=candidates(db,job_id)
        payload=json.loads(job.task_payload or '{}')
        prior=payload.get('delivery')
        limit=int(payload.get('limit') or 200)
        selected=[r for r in records if all((r[0],n) in clear for n in r[2].phones)]
        if prior:
            selected=[r for r in selected if r[0] in prior['references']]
        selected=selected[:limit]
        refs=[r[0] for r in selected]
        if not selected or (prior and refs!=prior['references']):
            raise HTTPException(409,'No complete cleared list. Check current evidence, exclusions and screening for every number.')
        rows=[HEADERS]
        audit=[EVIDENCE]
        screening_audit=[]
        for ref,lead,decision,checks,keys in selected:
            fields=decision.fields
            rows.append([lead.business_name,lead.website,lead.email if 'business_email' in fields else '',
                         phone(lead.phone,'UK') if 'business_phone' in fields else '',lead.decision_maker_name,
                         lead.decision_maker_title,lead.decision_maker_email if 'decision_maker_email' in fields else '',
                         phone(lead.decision_maker_phone,'UK') if 'decision_maker_phone' in fields else '',
                         '','','','Use the office line and ask for '+lead.decision_maker_name
                         if decision.tier=='agency_phone' else 'Published work line for '+lead.decision_maker_name,
                         'Unknown',decision.tier,ref])
            audit.extend(evidence_rows(ref,decision,checks))
            for n in decision.phones:
                screening_audit.append([ref,digest(n),clear[ref,n]])
            if not prior:
                db.add_all(CallerDelivery(key=key,job_id=job_id,reference=ref) for key in keys)
        summary=[['Policy',VERSION],['Job',str(job_id)],['Target',str(limit)],['Released',str(len(refs))],
                 ['Gap',str(limit-len(refs))],['Tracker snapshot',version]]
        summary.extend([k,str(n)] for k,n in Counter(r[2].tier for r in selected).items())
        title=get_profile(job.category)['name']
        if title not in RULES:
            title='Caller list'
        content=workbook([(title,rows),('Evidence',audit),('Summary',summary)])
        if not prior:
            payload['delivery']=dict(policy=VERSION,count=len(refs),references=refs,tracker=version,
                screened=screening_audit,released_at=datetime.now(timezone.utc).isoformat(),sha256=hashlib.sha256(content).hexdigest())
            job.task_payload=json.dumps(payload)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise HTTPException(409,'Another delivery already claimed one or more records. Refresh the preview.')
        else:
            db.rollback()
    return Response(content,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition':f'attachment; filename=caller_batch_{job_id}.xlsx',
                             'Cache-Control':'no-store','X-Released':str(len(refs))})
