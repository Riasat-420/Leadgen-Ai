"""Opt-in hybrid pilot. Bounded actors share a queue and one evidence gate.

Never run paid providers or use unknown sources. The existing batch entrypoints
remain intact. The coordinator resumes pending agency rows, deduplicates before
writing and records source yield. New source suggestions are not auto-enabled.
"""
from __future__ import annotations
import asyncio, datetime as dt, json, re, time, copy
from collections import Counter
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from database import Lead, ScrapeJob, Setting, SessionLocal
from research.qualification import assess,host,company_key,valid_source,exclusion_keys,phone
from research.contact_v6 import collect,person_keys,existing_keys,build_checks,contact_assess,profile_key
from research.contact_v6_job import enhance,tracker
from research.directory_research import discover_directory_candidates,fetch_public_source
from research.niche_profiles import get_profile
from research.research_cache import cached_search
from research.pipeline import enrich_lead
from scrapers.providers import public_search
from research.evidence_ledger import save_live
from research.safeguards import fresh

FASHION_SOURCE={'label':'British Made Clothing brand index','url':'https://www.britishmadeclothing.co.uk/brands','detail_path':'/brands','enabled':False,'max_bytes':3000000}
NATIONAL={'uk','united kingdom','gb','nationwide','all uk'}
FASHION=re.compile(r'\b(fashion|clothing|apparel|footwear|menswear|womenswear|garments?)\b',re.I)

def supported(category,city,country,query):
    profile=get_profile(category).get('name')
    return str(country).lower().strip() in NATIONAL and str(city).lower().strip() in NATIONAL and (profile=='Real Estate' or (profile=='Ecommerce' and bool(FASHION.search(query or ''))))

def fashion_cards(html,source=FASHION_SOURCE):
    """Only explicit external website linked from one named UK brand card."""
    soup=BeautifulSoup(html,'lxml');out=[];seen=set()
    for li in soup.select('li.row'):
        links=[a for a in li.select('a[href]') if a.get_text(' ',strip=True).lower()=='visit website']
        imgs=[i for i in li.select('img[alt]') if str(i.get('alt','')).lower().endswith(' logo')]
        if len(links)!=1 or len(imgs)!=1:continue
        name=str(imgs[0]['alt'])[:-5].strip();u=urljoin(source['url'],links[0]['href'])
        if not name or not valid_source(u) or host(u)==host(source['url']) or host(u) in {'facebook.com','instagram.com','linkedin.com','etsy.com','amazon.co.uk'}:continue
        t=li.get_text(' ',strip=True)
        if 'Made in the UK' not in t or name.casefold() not in t.casefold():continue
        if host(u) in seen:continue
        seen.add(host(u));out.append({'name':name,'website':u,'source':source['url'],'people':[]})
    return out

async def search(q,n):return await cached_search(public_search,q,n)

async def fashion_discover():
    raise ValueError('Commercial use of this source is on hold. Use an authorised domain list.')

async def run_actors(producers,process,*,workers=3,capacity=16,stop=None,metrics=None,on_progress=None,max_candidates=None):
    """Pure coordinator. Producers and consumers overlap; bounded backpressure.
    The caller owns final persistence and validates identity before queue entry.
    Exceptions are counted and never silently converted into successful leads.
    """
    queue=asyncio.Queue(maxsize=capacity);stats=metrics if metrics is not None else Counter()
    seen=set();lock=asyncio.Lock()
    async def allowed():return True if stop is None else await stop()
    async def produce(lane,fn):
        try:
            records=await fn()
            for row in records:
                if not await allowed():break
                async with lock:
                    key=row.get('key')
                    if not key or key in seen:stats['duplicate_queue']+=1;continue
                    if max_candidates is not None and len(seen)>=max_candidates:stats['candidate_cap_reached']=1;break
                    seen.add(key);stats['discovered:'+lane]+=1
                await queue.put((lane,row))
        except Exception as e:
            stats['error:'+lane]+=1
            stats['last_error:'+lane]=type(e).__name__
    async def consume():
        while True:
            item=await queue.get()
            try:
                if item is None:return
                lane,row=item
                if await allowed():
                    try:
                        outcome=await process(lane,row)
                        stats['checked:'+lane]+=1;stats['outcome:'+str(outcome)]+=1
                    except Exception as e:
                        stats['error:qualification']+=1;stats['last_error:qualification']=type(e).__name__
                    if on_progress:await on_progress(stats)
            finally:queue.task_done()
    consumers=[asyncio.create_task(consume()) for _ in range(max(1,min(workers,4)))]
    try:
        await asyncio.gather(*(produce(lane,fn) for lane,fn in producers.items()))
        await queue.join()
    finally:
        for _ in consumers:await queue.put(None)
        await asyncio.gather(*consumers)
    return stats

def _counts(db,job_id):
    rows=db.query(Lead).filter_by(scrape_job_id=job_id).all()
    return len(rows),sum(r.qualification_status=='qualified' and r.research_status=='completed' for r in rows),sum(r.qualification_status in ('qualified','contact_qualified') and r.research_status=='completed' for r in rows)

async def run_async(job_id):
    start=time.monotonic();metrics=Counter();suggestions=[];write_lock=asyncio.Lock()
    with SessionLocal() as db:
        job=db.get(ScrapeJob,job_id)
        if not job or job.status in ('cancelled','completed','failed'):return
        payload=json.loads(job.task_payload or '{}');category,city,country,query=job.category,job.city,job.country,job.query
        limit=min(100,int(payload['limit']));mode=payload.get('mode','contact_qualified')
        if not supported(category,city,country,query):
            job.status='failed';job.error_message='Hybrid pilot currently supports nationwide UK Real Estate and Fashion Ecommerce.';db.commit();return
        job.status='running';job.started_at=job.started_at or dt.datetime.utcnow();db.commit()
        known=tracker(db);known_domains=set();known_profiles=set()
        for row in db.query(Lead).all():
            if row.scrape_job_id!=job_id or row.research_status in ('completed','blocked'):
                known.update(existing_keys(row))
                if row.decision_maker_name and existing_keys(row):
                    try:sr=json.loads(row.research_checks or '{}').get('source_record',{}).get('source','')
                    except (ValueError,AttributeError):sr=''
                    for u in [row.website or '',sr]+str(row.source_urls or '').splitlines():
                        k=profile_key(u)
                        if k:known_profiles.add(k)
            if row.website:known_domains.add(host(row.website))
        saved_history=db.query(Setting).filter_by(key='hybrid_profile_scan_v8_1').first()
        try:history=json.loads(saved_history.value or '{}') if saved_history else {}
        except ValueError:history={}
        history={k:v for k,v in history.items() if isinstance(v,str) and fresh(v,1)} if isinstance(history,dict) else {}
        pending=[r.id for r in db.query(Lead).filter_by(scrape_job_id=job_id).all() if r.research_status not in ('completed','blocked')]
    prepared={};prep_sem=asyncio.Semaphore(3);source_detail={};last_scan_update=0.0
    def contact_key(r):return (r['source'],tuple(sorted(person_keys(r['name'],r['decision_maker_email'],r['decision_maker_phone']))))
    async def prepare_contact(r):
        r=copy.deepcopy(r);checks=build_checks(r,category,city,country)
        async with prep_sem:
            if await ready():
                try:await enhance(r,checks)
                except Exception:metrics['preparation_error']+=1
        metrics['provisional_prepared']+=1
        return r,checks
    async def on_candidate(r):
        k=contact_key(r)
        if k not in prepared and len(prepared)<50:
            prepared[k]=asyncio.create_task(prepare_contact(r));metrics['provisional_queued']+=1
    async def on_scan(kind,stage,scans,counts,errors):
        nonlocal last_scan_update
        for k,v in scans.items():metrics[k]=v
        for k,v in counts.items():metrics['source:'+k]=v
        for k,v in errors.items():metrics['source_error:'+k]=v
        now=time.monotonic()
        if stage in ('index','links','done') or now-last_scan_update>=3:
            last_scan_update=now;await progress(metrics)
    async def ready():
        while True:
            with SessionLocal() as db:
                j=db.get(ScrapeJob,job_id)
                if not j or j.status in ('cancelled','cancel_requested','completed','failed'):return False
                if j.status!='paused':
                    total,full,contact=_counts(db,job_id)
                    return (full if mode=='qualified' else contact)<limit
            await asyncio.sleep(1)
    async def agency():
        if get_profile(category)['name']=='Ecommerce':
            records=await fashion_discover()
        else:
            d=await discover_directory_candidates(category,city,search,limit=40);records=d['records'];metrics['directory_pages']=d['pages_checked'];metrics['directory_errors']=len(d['errors'])
            metrics.update({'directory_'+k:v for k,v in d.get('search_metrics',{}).items()})
            await progress(metrics)
        candidates=[]
        for r in records:
            domain=host(r.get('website'))
            if not domain or domain in known_domains or exclusion_keys(r.get('name'),r.get('website'),'',country)&known:continue
            candidates.append({**r,'key':'business:'+domain,'kind':'agency'})
        return candidates[:(100 if get_profile(category)['name']=='Ecommerce' else 50)]
    async def contact():
        if get_profile(category)['name']!='Real Estate':return []
        recs,detail=await collect(category,city,country,known_keys=known,stop=ready,
                                  known_profile_urls=known_profiles,recent_urls=set(history),
                                  on_record=on_candidate,on_scan=on_scan,max_unknown_pages=60)
        source_detail.update({k:v for k,v in detail.items() if k!='scanned_urls'})
        for k,v in detail.get('scan_metrics',{}).items():metrics[k]=v
        for k,v in detail.get('source_counts',{}).items():metrics['source:'+k]=v
        for k,v in detail.get('error_types',{}).items():metrics['source_error:'+k]=v
        metrics['duplicate_contact_total']=sum(detail.get('pre_skipped_known_person',{}).values())
        metrics['shared_route_conflicts']=detail.get('shared_route_conflicts',0)
        admitted=[r for r in recs if not person_keys(r['name'],r['decision_maker_email'],r['decision_maker_phone'])&known][:50]
        admitted_keys={contact_key(r) for r in admitted}
        # Retain only recent successful non-candidate scans. Do not suppress a
        # fresh eligible contact if the job was interrupted before persistence.
        candidate_profiles={profile_key(r['source']) for r in recs}
        history.update({k:v for k,v in detail.get('scanned_urls',{}).items() if k not in candidate_profiles})
        with SessionLocal() as db:
            st=db.query(Setting).filter_by(key='hybrid_profile_scan_v8_1').first()
            clean_history=dict(sorted(history.items(),key=lambda x:x[1],reverse=True)[:5000])
            if st:st.value=json.dumps(clean_history)
            else:db.add(Setting(key='hybrid_profile_scan_v8_1',value=json.dumps(clean_history)))
            db.commit()
        # Cancel provisional work on records that failed the final global route
        # uniqueness gate. Never persist a provisional record.
        unused=[t for k,t in prepared.items() if k not in admitted_keys]
        for t in unused:
            if not t.done():t.cancel()
        if unused:await asyncio.gather(*unused,return_exceptions=True)
        return [{**r,'key':'person:'+next(iter(sorted(person_keys(r['name'],r['decision_maker_email'],r['decision_maker_phone'])))),'kind':'contact'} for r in admitted]
    async def recovery():
        return [{'kind':'resume','id':i,'key':'resume:'+str(i)} for i in pending]
    async def scout():
        # Suggest only a new public directory, not a source authorized to scrape.
        terms='fashion clothing apparel brands' if get_profile(category)['name']=='Ecommerce' else 'independent estate agents commercial property agency'
        response=await search(f'UK {terms} trade association member directory',7)
        existing={host(x.get('url')) for x in get_profile(category).get('sources',[])}
        for item in response.get('results',[]):
            u=item.get('url');h=host(u)
            title=str(item.get('title',''));snippet=str(item.get('snippet',''));description=title+' '+snippet
            if valid_source(u) and h and h not in existing and not any(x in h for x in ('linkedin','facebook','google','bing','instagram','wikipedia','britannica','bbc.')) and re.search(r'\b(directory|members?|association|network|trade)\b',description,re.I) and re.search(r'\b(fashion|clothing|apparel|textiles|retail)\b' if get_profile(category)['name']=='Ecommerce' else r'\b(property|estate|lettings?|surveyors?)\b',description,re.I) and len(suggestions)<5:
                suggestions.append({'url':u,'title':str(item.get('title',''))[:150],'status':'suggestion_only'})
        metrics['scout_suggestions']=len(suggestions)
        return []
    async def progress(stats):
        # Only the coordinator writes status and outcomes.
        async with write_lock:
            with SessionLocal() as db:
                j=db.get(ScrapeJob,job_id)
                if not j or j.status!='running':return
                total,full,cc=_counts(db,job_id)
                scan_total=sum(v for k,v in stats.items() if k.startswith('profile_links:'))
                scanned=sum(v for k,v in stats.items() if k.startswith(('profile_fetched:','known_profile_skip:','recent_profile_skip:')))
                early_duplicates=sum(v for k,v in stats.items() if k.startswith(('known_profile_skip:','duplicate_contact:')))
                data=json.loads(j.task_payload or '{}');data.update({'actor_metrics':dict(stats),'source_metrics':{**source_detail,'source_counts':{k.split(':',1)[1]:v for k,v in stats.items() if k.startswith('discovered:') or k.startswith('source:')},'errors':{k:v for k,v in stats.items() if k.startswith(('error:','source_error:'))}},'qualified_count':full,'contact_qualified_count':cc,'agency_qualified_count':stats.get('outcome:agency_qualified',0),'eligible_candidates':total,'duplicate_skipped':early_duplicates+stats.get('duplicate_queue',0)+stats.get('outcome:duplicate',0),'profiles_seen':scan_total,'profiles_examined':scanned,'scout_suggestions':suggestions,'paid':False})
                j.task_payload=json.dumps(data);j.leads_scraped=total;j.leads_found=full if mode=='qualified' else cc;checked=sum(v for k,v in stats.items() if k.startswith('checked:'));j.progress=min(95,max(j.progress or 0,round(5+55*scanned/max(scan_total,1)+35*checked/max(1,limit),1)));db.commit()
    async def process(lane,r):
        if not await ready():return 'target_met'
        if r['kind']=='contact':
            t=prepared.get(contact_key(r))
            if t:
                r,checks=await t
            else:
                r,checks=await prepare_contact(r)
            async with write_lock:
                with SessionLocal() as db:
                    j=db.get(ScrapeJob,job_id)
                    if not j or j.status!='running':return 'stopped'
                    total,full,cc=_counts(db,job_id)
                    if (full if mode=='qualified' else cc)>=limit:return 'target_met'
                    key=person_keys(r['name'],r['decision_maker_email'],r['decision_maker_phone'])
                    if key&known or key&tracker(db) or any(key&existing_keys(x) for x in db.query(Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.business_name,Lead.email,Lead.phone).all()):return 'duplicate'
                    l=Lead(business_name=r['business_name'],website=r['website'],category=category,country=country,city=r['location'],decision_maker_name=r['name'],decision_maker_title=r['decision_maker_title'],decision_maker_email=r['decision_maker_email'],decision_maker_phone=r['decision_maker_phone'],email=r.get('business_email') or None,phone=r.get('business_phone') or None,linkedin_profile='\n'.join(r['socials']) or None,source='hybrid_contact',source_urls=r['source'],scrape_job_id=job_id,status='new',research_status='completed',hiring_status='Unknown',research_completed_at=dt.datetime.utcnow(),notes='Independent estate agent, '+r['location']+'.')
                    c=contact_assess(l,checks);f=assess(l,checks)
                    if c['status']!='contact_qualified' and f['status']!='qualified':return 'needs_review'
                    l.qualification_status='qualified' if f['status']=='qualified' else 'contact_qualified';l.qualification_reason='; '.join(f['reasons'] if l.qualification_status=='qualified' else c['reasons'])
                    checks.update({'contact_quality_v6':c,'qualification':f,'new_export_eligible':c['status']=='contact_qualified'});l.research_checks=json.dumps(checks,ensure_ascii=False)
                    db.add(l);db.flush();save_live(db,l,checks);db.commit();known.update(key);known_domains.add(host(l.website));return l.qualification_status
        async with write_lock:
            with SessionLocal() as db:
                if r['kind']=='resume':lid=r['id']
                else:
                    d=host(r['website'])
                    if d in known_domains or db.query(Lead).filter_by(website=r['website']).first():return 'duplicate'
                    l=Lead(business_name=r['name'],website=r['website'],category=category,country=country,city=city,source='hybrid_agency',source_urls=r['source'],scrape_job_id=job_id,status='researching',qualification_status='needs_review',research_status='pending',research_checks=json.dumps({'directory_seed':r['source'],'directory_seed_record':r}))
                    db.add(l);db.flush();lid=l.id;known_domains.add(d);db.commit()
        # Separate sessions read/research concurrently; SQLite commits are synchronous
        # and final status changes run under the coordinator lock.
        with SessionLocal() as db:
            l=db.get(Lead,lid)
            if not l:return 'missing'
            await enrich_lead(l,db,qualified_mode=True)
            checks=json.loads(l.research_checks or '{}')
        async with write_lock:
            with SessionLocal() as db:
                l=db.get(Lead,lid)
                if not l:return 'missing'
                key=person_keys(l.decision_maker_name,l.decision_maker_email,l.decision_maker_phone)
                if key and (key&known or any(key&existing_keys(x) for x in db.query(Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.business_name,Lead.email,Lead.phone).filter(Lead.id!=lid).all())):
                    l.qualification_status='needs_review';l.qualification_reason='Duplicate verified contact';db.commit();return 'duplicate'
                c=contact_assess(l,checks)
                if l.research_status=='completed' and l.qualification_status!='qualified' and c['status']=='contact_qualified':
                    l.qualification_status='contact_qualified';l.qualification_reason='; '.join(c['reasons']);checks['new_export_eligible']=True;l.research_checks=json.dumps(checks);db.commit()
                from research.dashboard_quality import classify
                agency=classify(l,checks).get('agency_qualified',False)
                if agency:save_live(db,l,checks);db.commit()
                if l.qualification_status in ('qualified','contact_qualified') or agency:known.update(key)
                return 'agency_qualified' if agency else l.qualification_status
    try:
        await run_actors({'agency':agency,'contact_first':contact,'resource_scout':scout,'resume':recovery},process,workers=3,capacity=16,stop=ready,metrics=metrics,on_progress=progress,max_candidates=100)
        await progress(metrics)
        with SessionLocal() as db:
            j=db.get(ScrapeJob,job_id)
            if j and j.status=='running':
                total,f,cc=_counts(db,job_id);j.leads_scraped=total;j.leads_found=f if mode=='qualified' else cc;j.progress=100;j.status='completed';j.completed_at=dt.datetime.utcnow();j.error_message=None if j.leads_found>=limit else f'{j.leads_found}/{limit} qualified; '+('per-source page budget reached' if any(k.startswith('page_budget_reached:') and v for k,v in metrics.items()) else 'enabled source candidates exhausted')+'; incomplete details retained for review.'
                data=json.loads(j.task_payload or '{}');data.update({'actor_metrics':dict(metrics),'qualified_count':f,'contact_qualified_count':cc,'agency_qualified_count':metrics.get('outcome:agency_qualified',0),'elapsed_seconds':round(time.monotonic()-start,2),'paid':False,'scout_suggestions':suggestions});j.task_payload=json.dumps(data);db.commit()
    except Exception as exc:
        with SessionLocal() as db:
            j=db.get(ScrapeJob,job_id)
            if j and j.status not in ('cancelled','paused'):
                j.status='failed';j.error_message='Hybrid pilot stopped: '+type(exc).__name__;j.completed_at=dt.datetime.utcnow();db.commit()
    finally:
        for t in prepared.values():
            if not t.done():t.cancel()
        if prepared:await asyncio.gather(*prepared.values(),return_exceptions=True)

def run(job_id):asyncio.run(run_async(job_id))
