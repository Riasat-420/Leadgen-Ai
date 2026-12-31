"""Research workspace metrics and explicitly configured source/niche controls.
All dashboard figures come from saved leads/jobs. No provider calls except local
Firecrawl health; no paid service or outreach operations.
"""
from __future__ import annotations
import datetime as dt,json,threading,os,tempfile
from collections import Counter,defaultdict
from pathlib import Path
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from database import Lead,ScrapeJob,Setting,get_db
from research.tracker_master import enabled as master_enabled, MASTER_SOURCE
from research.qualification import assess,valid_source,UK
from research.dashboard_quality import classify
from research.contact_v6 import (contact_assess,SOURCES,NETWORKS,sources_for,person_keys)
from research.niche_profiles import CONFIG_PATH,_validate,registry,get_profile,key,all_profiles
import httpx

router=APIRouter(prefix='/api/research/v6',tags=['research-v6'])
lock=threading.Lock()
PKT=dt.timezone(dt.timedelta(hours=5))

def parse(v):
    try:
        out=json.loads(v or '{}');return out if isinstance(out,dict) else {}
    except (ValueError,TypeError):return {}
def iso(v):return v.isoformat() if v else None
def counts(db,days):
    total=Counter({k:0 for k in ('discovered','qualified','agency_qualified','contact_qualified','fully_enriched','needs_review','duplicate','blocked','rejected','verified_contact','verified_full','saved_data_only','tracker_imported','other_sources','uk_records','outside_uk')})
    master_mode=master_enabled(db)
    total.update({'staging':0,'staging_qualified':0,'staging_agency_qualified':0,'staging_fully_enriched':0,'staging_evidence_verified':0})
    today=dt.datetime.now(PKT).date()
    daily={(today-dt.timedelta(days=i)).isoformat():Counter({'discovered':0,'qualified':0,'contact_qualified':0,'agency_qualified':0,'fully_enriched':0,'contact_ready':0}) for i in range(days)}
    by_source=defaultdict(Counter)
    cols=(Lead.id,Lead.created_at,Lead.category,Lead.country,Lead.city,Lead.address,Lead.source,Lead.status,Lead.research_status,Lead.qualification_status,Lead.research_checks,Lead.decision_maker_name,Lead.decision_maker_title,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone,Lead.website,Lead.business_name)
    for row in db.query(*cols).yield_per(500):
        checks=parse(row.research_checks);view=classify(row,checks)
        tier=view['tier'];full=tier=='fully_enriched';qualified=tier=='qualified'
        agency=view.get('agency_qualified',False);verified=view['evidence_verified'];verified_full=view['full_evidence_verified']
        if master_mode and row.source!=MASTER_SOURCE:
            total['staging']+=1;total['staging_qualified']+=int(qualified);total['staging_agency_qualified']+=int(agency);total['staging_fully_enriched']+=int(full);total['staging_evidence_verified']+=int(verified)
            adapter=checks.get('source_adapter')
            if adapter in SOURCES:
                by_source[adapter]['saved']+=1;by_source[adapter]['contact_qualified']+=int(verified);by_source[adapter]['fully_enriched']+=int(verified_full)
            continue
        total['discovered']+=1;total[tier]+=1;total['agency_qualified']+=int(agency)
        total['contact_qualified']+=int(verified);total['verified_contact']+=int(verified);total['verified_full']+=int(verified_full)
        total['saved_data_only']+=int((qualified or full) and not verified and not agency)
        total['duplicate']+=int(bool(checks.get('duplicate')));total['blocked']+=int(row.research_status=='blocked')
        total['tracker_imported']+=int(row.source=='google_sheet_import');total['other_sources']+=int(row.source!='google_sheet_import')
        uk=(row.country or '').strip().lower() in UK;total['uk_records']+=int(uk);total['outside_uk']+=int(not uk)
        if row.created_at:
            stamp=(row.created_at.replace(tzinfo=dt.timezone.utc) if row.created_at.tzinfo is None else row.created_at).astimezone(PKT).date().isoformat()
            if stamp in daily:
                daily[stamp]['discovered']+=1;daily[stamp]['fully_enriched']+=int(full);daily[stamp]['qualified']+=int(qualified)
                daily[stamp]['agency_qualified']+=int(agency);daily[stamp]['contact_ready']+=int((qualified and not agency) or full);daily[stamp]['contact_qualified']+=int(verified)
        adapter=checks.get('source_adapter')
        if adapter in SOURCES:
            by_source[adapter]['saved']+=1;by_source[adapter]['contact_qualified']+=int(verified);by_source[adapter]['fully_enriched']+=int(verified_full)
    return dict(total),[{'date':d,**data} for d,data in sorted(daily.items())],by_source


def job_rows(db):
    rows=[]
    for j in db.query(ScrapeJob).order_by(ScrapeJob.id.desc()).limit(200).all():
        p=parse(j.task_payload)
        rows.append({'id':j.id,'query':j.query,'category':j.category,'status':j.status,'mode':p.get('mode'),'provider':p.get('provider'),'released':p.get('delivery',{}).get('count',0),'direct_phone_count':p.get('direct_phone_count',0),'stop_reason':p.get('stop_reason'),
            'leads_found':j.leads_found,'leads_scraped':j.leads_scraped,'contact_qualified_count':p.get('contact_qualified_count'),'qualified_count':p.get('qualified_count'),'agency_qualified_count':p.get('agency_qualified_count',(p.get('manual_audit') or {}).get('agency_qualified_count',(p.get('v73_registry_postcode_pilot') or {}).get('agency_qualified',0))),
            'progress':j.progress,'created_at':iso(j.created_at),'completed_at':iso(j.completed_at),'started_at':iso(j.started_at),
            'error_message':j.error_message,'source_metrics':p.get('source_metrics',{}),'elapsed_seconds':p.get('elapsed_seconds'),'eligible_candidates':p.get('eligible_candidates'),'duplicate_skipped':p.get('duplicate_skipped'),'budget_usd':p.get('budget_usd',0)})
    return rows

def source_rows(jobs,by_source):
    rows=[]
    enabled=set(sources_for('Real Estate'))
    for adapter,urls in SOURCES.items():
        last=None;discovered=0;eligible=0;eligible_known=False;checked=0;errors=0
        for j in jobs:
            m=j.get('source_metrics') or {}
            if adapter not in m.get('source_counts',{}) and adapter not in m.get('errors',{}):continue
            if last is None:last=j
            discovered+=int(m.get('source_counts',{}).get(adapter,0))
            e=m.get('eligible_source_counts',{}).get(adapter)
            if e is not None:eligible+=int(e);eligible_known=True
            errors+=int(m.get('errors',{}).get(adapter,0));checked+=1
        c=by_source.get(adapter,{})
        q=int(c.get('contact_qualified',0));full=int(c.get('fully_enriched',0))
        if checked and not eligible_known and all(j.get('eligible_candidates')==j.get('contact_qualified_count') and j.get('status')=='completed' for j in jobs if adapter in (j.get('source_metrics') or {}).get('source_counts',{})):
            eligible=int(c.get('saved',0));eligible_known=True
        rows.append({'adapter':adapter,'label':NETWORKS[adapter],'url':urls[0],'niche':'Real Estate','enabled':adapter in enabled,'approved':adapter!='exp','saved':int(c.get('saved',0)),
            'discovered':discovered if checked else None,'eligible':eligible if eligible_known else None,'contact_qualified':q,'fully_enriched':full,
            'yield_pct':round(q/discovered*100,1) if discovered else None,'yield_basis':'stored eligible contacts / recorded raw cards',
            'last_job_id':last['id'] if last else None,'last_checked':(last['completed_at'] or last['started_at']) if last else None,'errors':errors,
            'status':'terms_hold' if adapter=='exp' else 'disabled' if adapter not in enabled else 'not tested' if not checked else 'partial' if errors else 'active'})
    return sorted(rows,key=lambda r:(r['yield_pct'] is None,-float(r['yield_pct'] or 0),r['label']))
def health():
    try:
        r=httpx.get('http://127.0.0.1:3002/health',timeout=1.5,trust_env=False)
        fc='healthy' if r.is_success and r.json().get('status')=='ok' else 'unavailable'
    except Exception:fc='unavailable'
    return {'leadgen':'healthy','firecrawl':fc,'paid':'disabled_by_default'}
@router.get('/overview')
def overview(days:int=Query(7,ge=1,le=90),db:Session=Depends(get_db)):
    tot,daily,by_source=counts(db,days);jobs=job_rows(db)
    setting=db.query(Setting).filter_by(key='tracker_exclusion_metadata_v5').first()
    recon_path=Path(__file__).resolve().parents[2]/'outputs'/'tracker_reconciliation_current.json'
    try:recon=parse(recon_path.read_text(encoding='utf8'))
    except OSError:recon={}
    return {'totals':tot,'daily':daily,'sources':source_rows(jobs,by_source),'jobs':jobs,'health':health(),'tracker_reconciliation':recon,
            'tracker_snapshot':parse(setting.value) if setting else {},'master_mode':master_enabled(db),'period_days':days,'timezone':'Asia/Karachi',
            'metric_note':'Saved-data tiers are mutually exclusive: Qualified, Fully Enriched, Needs Review, Rejected. Evidence-verified export counts are tracked separately. Daily cohorts use creation date. Duplicate and blocked counts are diagnostic.'}
@router.get('/sources')
def sources(db:Session=Depends(get_db)):
    _,_,by_source=counts(db,1)
    legacy=[{'niche':p['name'],**s} for p in all_profiles() for s in p.get('sources',[])]
    return {'sources':source_rows(job_rows(db),by_source),'directory_sources':legacy,'paid':False}

def save_config(data,path=None):
    p=Path(path or CONFIG_PATH);_validate(data)
    # In-place atomic replacement; all unmodified policies and prior sources stay.
    fd,tmp=tempfile.mkstemp(prefix='niche-v6-',suffix='.json',dir=p.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            json.dump(data,f,indent=2,ensure_ascii=False);f.write('\n');f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
class SourceToggle(BaseModel):
    adapter:str=Field(min_length=1,max_length=40)
    enabled:bool
@router.post('/source-toggle')
def source_toggle(req:SourceToggle):
    if req.enabled and req.adapter=='exp':raise HTTPException(400,'eXp automation is on hold under its source terms')
    if req.adapter not in SOURCES:raise HTTPException(400,'Only tested adapters may be enabled')
    with lock:
        data=json.loads(CONFIG_PATH.read_text(encoding='utf8'))
        p=next(x for x in data['profiles'] if x['name']=='Real Estate')
        enabled=set(p.get('contact_adapters',[]))
        if req.enabled:enabled.add(req.adapter)
        else:enabled.discard(req.adapter)
        p['contact_adapters']=[a for a in SOURCES if a in enabled]
        save_config(data)
    return {'adapter':req.adapter,'enabled':req.enabled,'contact_adapters':p['contact_adapters']}
class NicheUpdate(BaseModel):
    name:str=Field(min_length=2,max_length=100)
    aliases:list[str]=Field(default_factory=list,max_length=25)
    phone_policy:Literal['dual','one_attributed']='dual'
    contact_adapters:list[str]=Field(default_factory=list,max_length=10)
    enabled:bool=True
@router.post('/niche')
def niche_update(req:NicheUpdate):
    n=' '.join(req.name.split())
    if not key(n):raise HTTPException(400,'Niche name required')
    aliases=[' '.join(a.split()) for a in req.aliases if a.strip()]
    if any(len(a)>100 for a in aliases):raise HTTPException(400,'Alias too long')
    if req.contact_adapters and (key(n)!=key('Real Estate') or any(a not in SOURCES or a=='exp' for a in req.contact_adapters)):
        raise HTTPException(400,'Only verified real-estate adapters are currently enabled')
    with lock:
        data=json.loads(CONFIG_PATH.read_text(encoding='utf8'))
        row=next((r for r in data['profiles'] if key(r['name'])==key(n)),None)
        if row and key(row['name'])=='australia' and req.enabled:raise HTTPException(400,'This workspace is UK-only')
        for other in data['profiles']:
            if other is row:continue
            existing={key(other['name']),key(other.get('tracker_tab')),*[key(a) for a in other.get('aliases',[])]}-{''}
            if existing&{key(n),*[key(a) for a in aliases]}:raise HTTPException(400,'A name or alias overlaps another niche')
        if row is None:
            row={'name':n,'tracker_tab':n,'sources':[]};data['profiles'].append(row)
        row.update({'aliases':list(dict.fromkeys(aliases)),'phone_policy':req.phone_policy,'email_policy':'dual','enabled':req.enabled,
            'require_named_role':True,'require_source_evidence':True,'country':'UK','contact_adapters':list(dict.fromkeys(req.contact_adapters))})
        save_config(data)
    return {'profile':get_profile(n),'status':'saved'}
class SourceSuggestion(BaseModel):
    niche:str=Field(min_length=2,max_length=100)
    label:str=Field(min_length=2,max_length=100)
    url:str=Field(min_length=10,max_length=600)
@router.post('/source-suggestion')
def suggest_source(req:SourceSuggestion):
    if not valid_source(req.url) or not req.url.startswith('https://'):raise HTTPException(400,'HTTPS public source URL required')
    with lock:
        data=json.loads(CONFIG_PATH.read_text(encoding='utf8'))
        row=next((r for r in data['profiles'] if key(r['name'])==key(req.niche)),None)
        if not row:raise HTTPException(400,'Create niche profile first')
        if any(s.get('url')==req.url for s in row.get('sources',[])):raise HTTPException(409,'Source already listed')
        # A suggestion is NEVER automatically fetched or enabled. A separately
        # tested adapter/configuration is required for actual network access.
        row.setdefault('sources',[]).append({'label':req.label,'url':req.url,'enabled':False,'status':'pending_source_review'})
        save_config(data)
    return {'status':'pending_source_review','enabled':False}


BRANDING_KEY='workspace_branding_v6'
BRANDING_DEFAULT={
 'display_name':'Muhammad Riasat Ali','greeting_name':'Dev Riasat','role':'Developer / Administrator',
 'workspace_name':'NSOL BPO','app_name':'LeadGen AI','attribution':'by Dev Riasat','accent':'#F4BD28','logo_data':'',
}
class BrandingUpdate(BaseModel):
    display_name:str=Field(min_length=2,max_length=100)
    greeting_name:str=Field(min_length=1,max_length=60)
    role:str=Field(default='',max_length=100)
    workspace_name:str=Field(min_length=1,max_length=100)
    app_name:str=Field(min_length=1,max_length=70)
    attribution:str=Field(default='',max_length=100)
    accent:str=Field(default='#F4BD28',pattern=r'^#[0-9A-Fa-f]{6}$')
    logo_data:str=Field(default='',max_length=1400000)
def validate_logo(data):
    if not data:return
    import base64,binascii,re
    match=re.fullmatch(r'data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)',data)
    if not match:raise HTTPException(400,'Logo must be PNG, JPEG or WebP.')
    try:raw=base64.b64decode(match.group(2),validate=True)
    except (ValueError,binascii.Error):raise HTTPException(400,'Invalid image data')
    if len(raw)>1024*1024:raise HTTPException(400,'Logo must be smaller than 1 MB')
    signatures={'png':raw.startswith(b'\x89PNG\r\n\x1a\n'),'jpeg':raw.startswith(b'\xff\xd8\xff'),'webp':raw.startswith(b'RIFF') and raw[8:12]==b'WEBP'}
    if not signatures[match.group(1)]:raise HTTPException(400,'Image format does not match file')
@router.get('/branding')
def get_branding(db:Session=Depends(get_db)):
    item=db.query(Setting).filter_by(key=BRANDING_KEY).first()
    saved=parse(item.value) if item else {}
    return {'branding':{**BRANDING_DEFAULT,**{k:v for k,v in saved.items() if k in BRANDING_DEFAULT}}}
@router.post('/branding')
def update_branding(req:BrandingUpdate,db:Session=Depends(get_db)):
    data=req.model_dump()
    validate_logo(data['logo_data'])
    for k in ('display_name','greeting_name','workspace_name','app_name','role','attribution'):
        data[k]=' '.join(data[k].split())
        if k in ('display_name','greeting_name','workspace_name','app_name') and not data[k]:raise HTTPException(400,'Required profile fields cannot be blank')
    setting=db.query(Setting).filter_by(key=BRANDING_KEY).first()
    if setting:setting.value=json.dumps(data,ensure_ascii=False)
    else:db.add(Setting(key=BRANDING_KEY,value=json.dumps(data,ensure_ascii=False)))
    db.commit()
    return {'branding':data,'status':'saved'}
