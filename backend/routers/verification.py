import json
import os
import threading
import uuid
import csv
import io
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db, get_setting, set_setting, VerificationBatch, VerifiedRecord, Lead
import verification as service
from verification_xlsx import workbook

router=APIRouter(prefix='/api/verification',tags=['verification'])
EXPORTS=Path(__file__).resolve().parents[2]/'data'/'exports'
IMPORT_LOCK=threading.Lock()


class ImportRequest(BaseModel):
    name: str=Field(default='Imported leads',max_length=200)
    text: str=Field(max_length=10_000_000)
    mapping: dict[str,str]=Field(default_factory=dict)
    town: str=Field(default='',max_length=200)
    country: str=Field(default='United Kingdom',max_length=100)


class KeyRequest(BaseModel):
    key: str=Field(max_length=300)


@router.post('/parse-upload')
async def parse_upload(file: UploadFile = File(...)):
    filename=(file.filename or '').lower()
    raw=await file.read()
    if len(raw)>10_000_000:
        raise HTTPException(413,'Maximum file size is 10 MB.')
    try:
        if filename.endswith('.xlsx'):
            from openpyxl import load_workbook
            workbook=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
            output=io.StringIO()
            writer=csv.writer(output)
            for row in workbook.active.iter_rows(values_only=True):
                writer.writerow(['' if value is None else value for value in row])
            workbook.close()
            text=output.getvalue()
        elif filename.endswith(('.csv','.tsv','.txt')):
            text=raw.decode('utf-8-sig')
        else:
            raise HTTPException(415,'Choose an XLSX, CSV, TSV or TXT file.')
        return {'filename':file.filename,'text':text}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400,f'Could not read spreadsheet: {type(exc).__name__}')


@router.get('/configuration')
def configuration():
    return {'companies_house_configured':bool(get_setting('companies_house_api_key','') or os.getenv('COMPANIES_HOUSE_API_KEY','')),
            'export_folder':str(EXPORTS),'fields':service.FIELDS,'aliases':service.ALIASES}


@router.put('/configuration')
def configure(body: KeyRequest):
    set_setting('companies_house_api_key',body.key.strip())
    return configuration()


@router.post('/preview')
def preview(body: ImportRequest):
    try:
        rows=service.parse_input(body.text)
        return {'count':len(rows),'columns':list(rows[0]),'rows':[service.normalise(r,body.mapping,body.town,body.country) for r in rows[:5]]}
    except (ValueError,TypeError) as e: raise HTTPException(400,str(e))


@router.post('/import')
def import_batch(body: ImportRequest, db:Session=Depends(get_db)):
    try: rows=service.parse_input(body.text)
    except (ValueError,TypeError) as e: raise HTTPException(400,str(e))
    with IMPORT_LOCK:
        batch=VerificationBatch(name=body.name); db.add(batch); db.flush()
        previous=[(r.id,json.loads(r.identity)) for r in db.query(VerifiedRecord).filter(VerifiedRecord.duplicate_of.is_(None),VerifiedRecord.state!='rejected').all()]
        legacy=[(r.id,service.normalise({'company_name':r.business_name,'website':r.website,'town':r.city,'company_phone':r.phone,'general_email':r.email})) for r in db.query(Lead).all()]
        for raw in rows:
            identity=service.normalise(raw,body.mapping,body.town,body.country)
            row=VerifiedRecord(batch_id=batch.id,raw=json.dumps(raw,ensure_ascii=False),identity=json.dumps(identity,ensure_ascii=False),state='pending')
            matches=[(rid,service.match(identity,other)) for rid,other in previous]
            matches=[(rid,kind) for rid,kind in matches if kind]
            result={'fields':{},'issues':[],'matches':matches}
            certain=[rid for rid,kind in matches if kind=='duplicate']
            uncertain=[rid for rid,kind in matches if kind in ('conflict','possible')]
            if len(certain)==1 and not uncertain:
                row.state='duplicate'; row.duplicate_of=certain[0]
            elif matches:
                row.state='review'; result['issues'].append('Possible duplicate or conflicting identity. Review before verification/export.')
            elif not identity['company_name']:
                row.state='review'; result['issues'].append('Company name missing. Map the correct column.')
            legacy_matches=[rid for rid,other in legacy if service.match(identity,other)]
            if legacy_matches and row.state=='pending':
                row.state='review'; result['issues'].append('Possible existing Leads match; confirm this record before verification.')
                result['existing_lead_ids']=legacy_matches
            row.result=json.dumps(result); db.add(row); db.flush()
            if row.state!='duplicate': previous.append((row.id,identity))
        db.commit()
    threading.Thread(target=service.process_queue,daemon=True).start()
    return {'batch_id':batch.id,'rows':len(rows)}


@router.get('/batches')
def batches(db:Session=Depends(get_db)):
    return [{'id':b.id,'name':b.name,'created_at':b.created_at.isoformat()} for b in db.query(VerificationBatch).order_by(VerificationBatch.id.desc()).limit(100)]


@router.get('/batches/{batch_id}')
def get_batch(batch_id:int,db:Session=Depends(get_db)):
    batch=db.get(VerificationBatch,batch_id)
    if not batch: raise HTTPException(404,'Batch not found')
    rows=db.query(VerifiedRecord).filter_by(batch_id=batch_id).order_by(VerifiedRecord.id).all()
    return {'id':batch.id,'name':batch.name,'counts':{s:sum(r.state==s for r in rows) for s in ('pending','running','ready','review','approved','duplicate','rejected')},
        'records':[{'id':r.id,'state':r.state,'duplicate_of':r.duplicate_of,'identity':json.loads(r.identity),'result':json.loads(r.result)} for r in rows]}


class Review(BaseModel):
    action:Literal['approve','reject','verify','duplicate']
    note:str=Field(min_length=3,max_length=2000)
    fields:dict=Field(default_factory=dict)
    identity:dict=Field(default_factory=dict)
    duplicate_of:int|None=None


@router.post('/records/{record_id}/review')
def review(record_id:int,body:Review,db:Session=Depends(get_db)):
    row=db.get(VerifiedRecord,record_id)
    if not row: raise HTTPException(404,'Record not found')
    if row.state in ('pending','running'): raise HTTPException(409,'Wait for verification to finish.')
    result=json.loads(row.result); identity=json.loads(row.identity)
    result.setdefault('reviews',[]).append({'action':body.action,'note':body.note,'checked_at':service.now()})
    if body.action=='duplicate':
        target=db.get(VerifiedRecord,body.duplicate_of) if body.duplicate_of else None
        if not target or target.id==row.id or target.duplicate_of or target.state=='rejected':
            raise HTTPException(400,'Choose a different canonical record ID, not another duplicate or rejected record.')
        # Do not permit a cycle by making a canonical parent into its own descendant.
        if db.query(VerifiedRecord).filter_by(duplicate_of=row.id).first():
            raise HTTPException(400,'This record has duplicates linked to it; review those links first.')
        row.duplicate_of=target.id; row.state='duplicate'
    elif body.action=='reject': row.state='rejected'
    elif body.action=='verify':
        for k in service.ALIASES:
            if k in body.identity: identity[k]=str(body.identity[k] or '').strip()
        identity=service.normalise(identity,country=identity.get('country','United Kingdom'))
        if not identity['company_name']: raise HTTPException(400,'Company name is required.')
        row.identity=json.dumps(identity); row.state='pending'; row.duplicate_of=None
    else:
        fields=result.setdefault('fields',{})
        for k,v in body.fields.items():
            if k not in service.FIELDS: raise HTTPException(400,'Unknown field: '+k)
            if v is None: fields.pop(k,None); continue
            if not isinstance(v,dict) or not all(str(v.get(p,'')).strip() for p in ('value','source_url','evidence_snippet')):
                raise HTTPException(400,'Each field requires value, source_url and evidence_snippet.')
            if not str(v['source_url']).startswith(('http://','https://')): raise HTTPException(400,'Use an HTTP(S) evidence URL.')
            value=str(v['value'])
            if k.endswith('phone'): value=service.normalise_phone(value,identity.get('country',''))
            fields[k]=service.evidence(value,str(v['source_url']),str(v['evidence_snippet']),'human_review')
        if not all(fields.get(k,{}).get('value') for k in ('company_name','website','town')):
            raise HTTPException(400,'Approve company name, website and town with evidence first.')
        if not all(fields.get(k,{}).get('value') for k in ('person_name','person_role')):
            raise HTTPException(400,'A decision-maker name and role with public evidence are required before approval.')
        if any(k in fields for k in ('named_work_email','direct_work_phone')) and not fields.get('person_name',{}).get('value'):
            raise HTTPException(400,'Named contacts require an evidenced person name.')
        if fields.get('direct_work_phone',{}).get('value') and fields['direct_work_phone']['value']==fields.get('company_phone',{}).get('value'):
            raise HTTPException(400,'Keep a shared company number as company_phone; do not label it a direct line.')
        if fields.get('named_work_email',{}).get('value') and service.ROLE_EMAIL.match(fields['named_work_email']['value']):
            raise HTTPException(400,'A role mailbox belongs in general_email, not named_work_email.')
        row.state='approved'; row.duplicate_of=None
        result['company_status']='human_reviewed'
    row.result=json.dumps(result,ensure_ascii=False); db.commit()
    if row.state=='pending': threading.Thread(target=service.process_queue,daemon=True).start()
    return {'id':row.id,'state':row.state}


HEADERS=['Company Name','Company Website','Business Email','Business Phone','Decision-maker Name','Decision-maker Job Title','Decision-maker Email','Decision-maker Phone','LinkedIn Profile','Note','Hiring Status (Hiring / Not Hiring / Unknown)']
ORDER=['company_name','website','general_email','company_phone','person_name','person_role','named_work_email','direct_work_phone','linkedin_profile']


def verified_phone_fields(fields):
    from research.qualification import phone, valid_source
    from research.safeguards import fresh, suitable
    for key in ('company_phone','direct_work_phone'):
        item=fields.get(key) or {}
        number=phone(item.get('value'),'UK')
        if (suitable(number,item.get('evidence_snippet'),key=='direct_work_phone')
                and valid_source(item.get('source_url')) and item.get('evidence_snippet') and fresh(item.get('checked_at'))):
            yield key


def export_sheets(rows):
    leads=[HEADERS]; evidence_rows=[['Record ID','Company','Field','Value','Source URL','Evidence snippet','Checked at','Basis']]
    review_rows=[['Record ID','Company','Status','Reason','Candidates / registry','Review history']]
    duplicates=[['Record ID','Company','Canonical record ID']]; raw=[['Record ID','Original input JSON']]
    for row in rows:
        identity=json.loads(row.identity); result=json.loads(row.result); fields=result.get('fields',{})
        raw.append([row.id,row.raw])
        phones=set(verified_phone_fields(fields))
        if row.state in ('ready','approved') and not row.duplicate_of and phones and all(fields.get(k,{}).get('value') for k in ('person_name','person_role')):
            shown={k:v for k,v in fields.items() if not k.endswith('phone') or k in phones}
            note=result.get('notes','')+' '+('Missing person/contact fields are not verified.' if not fields.get('person_name') else '')
            leads.append([shown.get(k,{}).get('value','') for k in ORDER]+[note.strip(),'Unknown'])
        elif row.state in ('ready','approved'):
            review_rows.append([row.id,identity.get('company_name',''),row.state,'Suitable evidenced phone, name or role missing','',''])
        elif row.state=='duplicate': duplicates.append([row.id,identity.get('company_name',''),row.duplicate_of])
        else: review_rows.append([row.id,identity.get('company_name',''),row.state,'; '.join(result.get('issues',[])),json.dumps({'candidates':result.get('candidates',{}),'registry':result.get('registry',{})},ensure_ascii=False),json.dumps(result.get('reviews',[]),ensure_ascii=False)])
        for k,v in fields.items():
            evidence_rows.append([row.id,identity.get('company_name',''),k,v.get('value',''),v.get('source_url',''),v.get('evidence_snippet',''),v.get('checked_at',''),v.get('basis','')])
    return [('Research only',leads),('Evidence',evidence_rows),('Needs review',review_rows),('Duplicates',duplicates),('Raw input',raw)]


@router.post('/batches/{batch_id}/export')
def export(batch_id:int,db:Session=Depends(get_db)):
    if not db.get(VerificationBatch,batch_id): raise HTTPException(404,'Batch not found')
    rows=db.query(VerifiedRecord).filter_by(batch_id=batch_id).order_by(VerifiedRecord.id).all()
    if any(r.state in ('pending','running') for r in rows): raise HTTPException(409,'Wait for verification to finish before exporting.')
    EXPORTS.mkdir(parents=True,exist_ok=True)
    name=f'verified_batch_{batch_id}_{uuid.uuid4().hex[:10]}.xlsx'
    (EXPORTS/name).write_bytes(workbook(export_sheets(rows)))
    return {'filename':name,'full_path':str(EXPORTS/name),'folder':str(EXPORTS),
            'download_url':f'/api/verification/download/{name}'}


@router.get('/download/{filename}')
def download(filename:str):
    import re
    if not re.fullmatch(r'verified_batch_\d+_[a-f0-9]{10}\.xlsx',filename): raise HTTPException(404)
    path=EXPORTS/filename
    if not path.is_file(): raise HTTPException(404)
    return FileResponse(path,filename=filename,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
