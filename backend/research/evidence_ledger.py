"""Persistent, identity-bound proof for existing work contacts.
Historical workbook evidence is kept distinct from fresh web retrieval.
Never use a source hint as proof of a value, or reuse evidence for a different person.
"""
from __future__ import annotations
import datetime as dt,hashlib,json,re
from collections import Counter,defaultdict
from urllib.parse import urlsplit
from sqlalchemy import Column,Integer,String,Text,DateTime,UniqueConstraint
from sqlalchemy.orm import Session
from database import Base,Lead
from research.qualification import norm,phone,email,shared_email,valid_source,host,UK
from research.niche_profiles import get_profile
from research.contact_v6 import contact_assess
from research.qualification import assess

FIELDS={'business_email':'email','business_phone':'phone','decision_maker_name':'decision_maker_name','decision_maker_title':'decision_maker_title','decision_maker_email':'decision_maker_email','decision_maker_phone':'decision_maker_phone','website':'website','linkedin_profile':'linkedin_profile'}
CORE=('decision_maker_name','decision_maker_title','decision_maker_email','decision_maker_phone')
class ContactEvidence(Base):
    __tablename__='contact_evidence_ledger'
    id=Column(Integer,primary_key=True)
    lead_id=Column(Integer,index=True,nullable=False)
    identity_key=Column(String,index=True,nullable=False)
    field=Column(String,nullable=False)
    value=Column(Text,nullable=False)
    normalized=Column(String,nullable=False)
    source_url=Column(Text,nullable=False)
    source_host=Column(String,index=True,nullable=False)
    checked_at=Column(String,nullable=False)
    basis=Column(String,nullable=False)
    provenance=Column(String,nullable=False)
    fit_context=Column(Text,default='{}')
    created_at=Column(DateTime,default=dt.datetime.utcnow)
    __table_args__=(UniqueConstraint('identity_key','field','normalized','source_url','checked_at','basis',name='uq_contact_evidence_ledger'),)

def val(lead,f):return str(getattr(lead,f,None) or '').strip()
def normalize(k,v):
    if 'phone' in k:return phone(v,'UK')
    if 'email' in k:return email(v)
    if k in ('website','linkedin_profile'):return str(v or '').strip().rstrip('/')
    return norm(v)
def identity_key(lead):
    # Exact current identity. Email or exact website is necessary to avoid
    # conflating people with common names on a network directory.
    c=norm(val(lead,'business_name'));p=norm(val(lead,'decision_maker_name'))
    anchor=email(val(lead,'decision_maker_email')) or normalize('website',val(lead,'website'))
    if not c or not p or not anchor:return ''
    return hashlib.sha256(json.dumps([get_profile(val(lead,'category'))['name'],c,p,anchor],ensure_ascii=False).encode()).hexdigest()
def urls(raw):
    raw=str(raw or '')
    out=[]
    for u in re.findall(r'https?://[^\s<>"|;,]+',raw):
        u=u.rstrip(').]}')
        try:
            p=urlsplit(u)
            if not valid_source(u) or not p.hostname or p.username or p.password or '.' not in p.hostname:continue
            if p.hostname in ('localhost','127.0.0.1') or p.hostname.endswith('.local'):continue
        except ValueError:continue
        if u not in out:out.append(u)
    return out
def fresh(stamp,days=30):
    from research.safeguards import fresh as valid_time
    return valid_time(stamp,days)
def source_value(lead,k,v):
    n=normalize(k,v)
    if not n:return ''
    if k=='decision_maker_email' and (shared_email(n) or n==email(val(lead,'email'))):return ''
    if k=='decision_maker_phone' and (not re.fullmatch(r'0(?:[12]\d{9}|7[1-5789]\d{8})',n) or n==phone(val(lead,'phone'),'UK')):return ''
    if k=='business_phone' and n==phone(val(lead,'decision_maker_phone'),'UK'):return ''
    if k=='business_email' and n==email(val(lead,'decision_maker_email')):return ''
    return n
def store(db,lead,k,v,source,stamp,basis,provenance,fit=None,seen=None):
    key=identity_key(lead);n=source_value(lead,k,v)
    if not key or k not in FIELDS or not n or not urls(source) or not stamp:return False
    source=urls(source)[0];sig=(key,k,n,source,stamp,basis)
    if seen is not None:
        if sig in seen:return False
        seen.add(sig)
    elif db.query(ContactEvidence.id).filter_by(identity_key=key,field=k,normalized=n,source_url=source,checked_at=stamp,basis=basis).first():return False
    db.add(ContactEvidence(lead_id=lead.id,identity_key=key,field=k,value=str(v).strip(),normalized=n,source_url=source,source_host=host(source),checked_at=stamp,basis=basis,provenance=provenance,fit_context=json.dumps(fit or {},ensure_ascii=False)))
    return True
def saved(db,lead):
    if not isinstance(db,Session) or not identity_key(lead):return []
    return db.query(ContactEvidence).filter_by(identity_key=identity_key(lead)).order_by(ContactEvidence.checked_at.desc(),ContactEvidence.id.desc()).all()
def as_proof(e,lead):
    value=val(lead,FIELDS[e.field])
    # Only identical saved field values qualify. Canonicalize phones/emails
    # for strict assess; never upgrade old evidence to a new check date.
    if not value or normalize(e.field,value)!=e.normalized:return None
    if not source_value(lead,e.field,value) or not fresh(e.checked_at):return None
    try: excerpt=json.loads(e.fit_context or '{}').get('excerpt')
    except (TypeError,ValueError,AttributeError):excerpt=None
    return {**({'excerpt':excerpt} if excerpt else {}),'value':normalize(e.field,value) if 'email' in e.field or 'phone' in e.field else value,'source_url':e.source_url,'checked_at':e.checked_at,'basis':e.basis,'provenance':e.provenance}
def reuse(db,lead,checks,rows=None):
    rows=saved(db,lead) if rows is None else rows
    evidence=checks.setdefault('contact_evidence',{});reused=[];contexts=[]
    for e in rows:
        if e.field not in CORE+('business_email','business_phone'):continue
        p=as_proof(e,lead)
        if not p:continue
        old=evidence.get(e.field,{})
        if not old or normalize(e.field,old.get('value'))!=normalize(e.field,p['value']) or not fresh(old.get('checked_at')):
            evidence[e.field]=p
        reused.append(e.field)
        try:fit=json.loads(e.fit_context or '{}')
        except ValueError:fit={}
        if all(fit.get(k) for k in ('identity','niche','geography')):contexts.append(fit)
    if contexts and all(k in evidence and fresh(evidence[k].get('checked_at')) for k in CORE):
        for k in ('identity','niche','geography'):checks.setdefault('fit',{})[k]=True
        checks['fit']['basis']='saved_prior_research_evidence'
        checks['fit']['evidence_context']=contexts[0]
        # Count actual documented historical sources separately, never present
        # the number as new live pages fetched by the current job.
        old_sources={e.source_url for e in rows if as_proof(e,lead) and e.field in CORE+('business_email','business_phone')}
        checked=checks.setdefault('website',{})
        checked['historical_sources']=len(old_sources)
        if not checked.get('pages'):checked.update({'pages':len(old_sources),'status':'historical_source_evidence','provider':'evidence_ledger','live_pages':0})
    return sorted(set(reused))
def seed_urls(rows):
    # Source URLs previously attached to a particular named contact; no
    # guessed URLs; skip profile-social links and inaccessible login pages.
    out=[]
    for e in rows:
        if e.field in ('linkedin_profile',):continue
        if host(e.source_url) in ('linkedin.com','uk.linkedin.com','facebook.com','instagram.com'):continue
        if e.source_url not in out:out.append(e.source_url)
    return out
def save_live(db,lead,checks):
    if not isinstance(db,Session):return 0
    count=0
    fit={k:bool(checks.get('fit',{}).get(k)) for k in ('identity','niche','geography')}
    # Only current web evidence (not historical workbook rows) is inserted as live.
    for k,e in checks.get('contact_evidence',{}).items():
        if k not in FIELDS or not isinstance(e,dict) or not e.get('checked_at') or 'workbook' in str(e.get('basis','')) or 'prior_research' in str(e.get('provenance','')):continue
        if normalize(k,val(lead,FIELDS[k]))!=normalize(k,e.get('value')):continue
        count+=store(db,lead,k,e['value'],e.get('source_url'),e['checked_at'],e.get('basis','live_research'),'v7_live_public_source',{**fit,'excerpt':str(e.get('excerpt') or '')[:700]})
    return count
def requalify(lead,checks):
    # Historical proof may be independently sourced without being fetched
    # again today. Mark its provenance, never treat an existing tracker record
    # as fresh export eligibility.
    checks['new_export_eligible']=False
    checks.pop('duplicate',None)
    if checks.get('pipeline',{}).get('status')=='failed':checks.pop('pipeline',None)
    full=assess(lead,checks);contact=contact_assess(lead,checks)
    checks['qualification']=full;checks['contact_quality']=full;checks['contact_quality_v6']=contact
    lead.qualification_status='qualified' if full['status']=='qualified' else contact['status']
    lead.qualification_reason='; '.join(full['reasons'] if lead.qualification_status=='qualified' else contact['reasons'])
    if lead.qualification_status in ('qualified','contact_qualified'):lead.research_status='completed'
    return lead.qualification_status
def metrics(db):
    rows=db.query(ContactEvidence).all();by=defaultdict(lambda:{'records':set(),'fields':set(),'n':0,'last_checked':'','historical':0,'live':0})
    ids=set()
    for e in rows:
        ids.add(e.identity_key);d=by[e.source_host];d['records'].add(e.identity_key);d['fields'].add((e.identity_key,e.field));d['n']+=1
        d['last_checked']=max(d['last_checked'],e.checked_at);d['historical']+=int('workbook' in e.basis);d['live']+=int('workbook' not in e.basis)
    return {'evidence_records':len(rows),'unique_lead_identities':len(ids),'unique_fields':len({(e.identity_key,e.field) for e in rows}),'sources':[{'host':h,'records':len(d['records']),'fields':len(d['fields']),'evidence_rows':d['n'],'historical_rows':d['historical'],'live_rows':d['live'],'last_checked':d['last_checked']} for h,d in sorted(by.items(),key=lambda p:-len(p[1]['records']))],'paid':False}
