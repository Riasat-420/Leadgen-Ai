"""Persist v6 contact-first results without overwriting prior lead records."""
import asyncio,datetime as dt,json,time
from collections import Counter
from database import Lead,ScrapeJob,Setting,SessionLocal
from research.contact_v6 import (collect,person_keys,existing_keys,contact_assess,build_checks,
                                sources_for,canon_mail,NETWORKS,SOCIAL,profile_key)
from research.qualification import assess,host,company_match,phone,email,shared_email,valid_source
from research.research_cache import cached_crawl,cached_search
from scrapers.providers import crawl_with_fallback,public_search,firecrawl_scrape,FIRECRAWL_LOCAL
from scrapers.site_crawler import crawl_website
from research.qualification import norm

async def enhance(rec,checks):
    """Only separate routes from the individually linked microsite. Never copy
    the parent network contact or replace the published named mobile/email."""
    website=rec.get('website','')
    async def fast_crawl(url):
        # Local Firecrawl only, capped page count and timeout. Fallback never
        # invokes configured paid OpenAI, Gemini or hosted crawl providers.
        if FIRECRAWL_LOCAL:
            try:
                result=await asyncio.wait_for(firecrawl_scrape(url,max_pages=2,request_timeout=5),timeout=14)
                if result.get('pages'):return result
            except Exception as exc:
                if getattr(getattr(exc,'response',None),'status_code',None) in (401,403,429):
                    return {'pages':[], 'status':'blocked'}
        return await crawl_website(url,max_pages=2,budget=10)
    pages=[];result={}
    if valid_source(website) and host(website)!=host(rec['source']):
        try:
            result=await asyncio.wait_for(cached_crawl(fast_crawl,website),timeout=25)
            pages=[p for p in result.get('pages',[]) if host(p.get('url'))==host(website)]
            if not any(company_match(rec['name'],str(p.get('title',''))+' '+str(p.get('text',''))) for p in pages):pages=[]
        except Exception:pass
    ev=checks['contact_evidence'];stamp=dt.datetime.now(dt.timezone.utc).isoformat()
    for p in pages:
        # Only generic mailbox explicitly present on the individually linked
        # business website. Different named staff addresses are not business inboxes.
        for k,values,normalizer in [('business_email',p.get('business_emails',[]),email),('business_phone',p.get('business_phones',[]),lambda v:phone(v,'UK'))]:
            if rec.get(k):continue
            candidates={normalizer(v) for v in values}-{''}
            candidates-={rec['decision_maker_email'],rec['decision_maker_phone']}
            if k=='business_email':candidates={v for v in candidates if shared_email(v) and host(v.split('@')[-1])==host(website)}
            # Mobile might identify another individual. Only separate published
            # geographic office landline is safe here.
            else:candidates={v for v in candidates if v.startswith(('01','02','03'))}
            if len(candidates)==1:
                rec[k]=next(iter(candidates));ev[k]={'value':rec[k],'source_url':p['url'],'checked_at':stamp,'basis':'individually_linked_business_page'}
    for u in result.get('socials',[]) if pages else []:
        if valid_source(u) and host(u) in SOCIAL and 'linkedin.com/in/' in u and company_match(rec['name'],u.replace('-',' ')) and u not in rec['socials']:rec['socials'].append(u)
    social_evidence=[]
    if not rec.get('socials'):
        # Exact professional public search result, not guessed profile or
        # contact data. A search match requires the full name plus current
        # network branding or exact regional + estate-agent context.
        q=f'"{rec["name"]}" "{NETWORKS[rec["adapter"]]}" estate agent LinkedIn'
        try:
            found=await asyncio.wait_for(cached_search(public_search,q,5),timeout=8)
            for item in found.get('results',[]):
                url=item.get('url','');title=item.get('title','');snippet=item.get('snippet','')
                text=str(title)+' '+str(snippet)
                if not valid_source(url) or host(url) not in SOCIAL or not company_match(rec['name'],str(title)):continue
                if 'linkedin' in host(url) and '/in/' not in url:continue
                if not (company_match(NETWORKS[rec['adapter']],text) or (company_match(rec['location'],text) and ('estate agent' in norm(text) or 'letting agent' in norm(text)))):continue
                if not ('linkedin' in host(url) or 'estate agent' in norm(text) or 'letting agent' in norm(text)):continue
                rec['socials'].append(url);social_evidence.append({'url':url,'title':title,'query':q,'basis':'matched_public_professional_search_result'});break
        except Exception:pass
    checks['social_profiles']={'status':'found' if rec['socials'] else 'no_results','urls':rec['socials'],'evidence':social_evidence}

def tracker(db,delivery_except=None):
    from database import CallerDelivery
    query=db.query(CallerDelivery.key)
    if delivery_except is not None:query=query.filter(CallerDelivery.job_id!=delivery_except)
    out={k for (k,) in query}
    for key in ('tracker_exclusion_keys_v2','prior_batch_exclusion_keys_v6','tracker_current_keys'):
        x=db.query(Setting).filter_by(key=key).first()
        if x:
            try:out.update(json.loads(x.value or '[]'))
            except ValueError:pass
    return out

async def ready(job_id):
    while True:
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id);status=job.status if job else 'cancelled'
        if status!='paused':return status not in ('cancelled','completed','failed')
        await asyncio.sleep(1)

async def run_async(job_id):
    started=time.monotonic()
    with SessionLocal() as db:
        job=db.get(ScrapeJob,job_id)
        if not job or job.status=='cancelled':return
        payload=json.loads(job.task_payload or '{}')
        category,city,country,limit,mode=job.category,job.city,job.country,payload['limit'],payload['mode']
        job.status='running';job.started_at=job.started_at or dt.datetime.utcnow();db.commit()
    async def progress(kind,count):
        if count%15:return
        with SessionLocal() as db:
            j=db.get(ScrapeJob,job_id)
            if not j or j.status!='running':return
            j.leads_scraped=count;j.progress=min(45,5+count//10);db.commit()
    try:
        known_profiles=set();last_scan=0.0
        with SessionLocal() as db:
            known=tracker(db)
            for row in db.query(Lead.business_name,Lead.website,Lead.source_urls,Lead.research_checks,Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone).all():
                known.update(existing_keys(row))
                if not row.decision_maker_name or not existing_keys(row):continue
                try:src=json.loads(row.research_checks or '{}').get('source_record',{}).get('source','')
                except (ValueError,AttributeError):src=''
                for u in [row.website or '',src]+str(row.source_urls or '').splitlines():
                    k=profile_key(u)
                    if k:known_profiles.add(k)
        async def scan(kind,stage,scans,counts,errors):
            nonlocal last_scan
            now=time.monotonic()
            if stage not in ('index','links','done') and now-last_scan<3:return
            last_scan=now
            total=sum(v for k,v in scans.items() if k.startswith('profile_links:'))
            examined=sum(v for k,v in scans.items() if k.startswith(('profile_fetched:','known_profile_skip:','recent_profile_skip:')))
            with SessionLocal() as db:
                job=db.get(ScrapeJob,job_id)
                if not job or job.status!='running':return
                data=json.loads(job.task_payload or '{}')
                data.update({'profiles_seen':total,'profiles_examined':examined,'duplicate_skipped':sum(v for k,v in scans.items() if k.startswith(('known_profile_skip:','duplicate_contact:'))),'source_metrics':{'source_counts':counts,'errors':errors},'actor_metrics':scans})
                job.task_payload=json.dumps(data);job.progress=max(job.progress or 0,min(45,round(5+40*examined/max(1,total),1)));db.commit()
        recs,metrics=await collect(category,city,country,progress=progress,stop=lambda:ready(job_id),known_keys=known,known_profile_urls=known_profiles,on_scan=scan,max_unknown_pages=60)
        if not await ready(job_id):return
        with SessionLocal() as db:
            exclusions=tracker(db)
            saved=set()
            for row in db.query(Lead.business_name,Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone).all():saved.update(existing_keys(row))
            fresh=[];duplicates=sum(metrics.get('pre_skipped_known_person',{}).values())+sum(v for k,v in metrics.get('scan_metrics',{}).items() if k.startswith('known_profile_skip:'))
            metrics.pop('scanned_urls',None)
            for rec in recs:
                keys=person_keys(rec['name'],rec['decision_maker_email'],rec['decision_maker_phone'])
                if not keys or keys&(exclusions|saved):duplicates+=1;continue
                saved.update(keys);fresh.append(rec)
            # Source has potentially more than target. First prioritize full
            # work-route evidence and official social, then stable source order.
            fresh.sort(key=lambda r:(-bool(r['business_phone']),-bool(r['socials']),r['adapter'],r['name']))
            job=db.get(ScrapeJob,job_id)
            if not job or job.status!='running':return
            payload=json.loads(job.task_payload or '{}')
            metrics['eligible_source_counts']=dict(Counter(r['adapter'] for r in fresh))
            payload.update({'source_metrics':metrics,'eligible_candidates':len(fresh),'duplicate_skipped':duplicates,'paid':False,'discovered_unique':len(recs)})
            job.leads_scraped=len(recs);job.progress=50;job.task_payload=json.dumps(payload);db.commit()
        # Bounded extra research; full tier may screen up to 2x target. Contact
        # qualification does not wait for generic research on known-good cards.
        selected=fresh[:min(2*limit,200) if mode=='qualified' else limit]
        sem=asyncio.Semaphore(5)
        async def prepare(rec):
            async with sem:
                if not await ready(job_id):return None
                checks=build_checks(rec,category,city,country)
                # For strict runs use targeted individual business enrichment.
                # Contact-first runs deliberately retain clearly labelled gaps.
                await enhance(rec,checks)
                return rec,checks
        count=Counter()
        for offset in range(0,len(selected),10):
            batch=await asyncio.gather(*(prepare(r) for r in selected[offset:offset+10]))
            if not await ready(job_id):return
            with SessionLocal() as db:
                job=db.get(ScrapeJob,job_id)
                if not job or job.status!='running':return
                # Recheck keys before commit to handle concurrently saved rows.
                current=tracker(db)
                for row in db.query(Lead.business_name,Lead.decision_maker_name,Lead.decision_maker_email,Lead.decision_maker_phone,Lead.email,Lead.phone).all():current.update(existing_keys(row))
                for pair in batch:
                    if not pair:continue
                    rec,checks=pair
                    keys=person_keys(rec['name'],rec['decision_maker_email'],rec['decision_maker_phone'])
                    if keys&current:count['concurrent_duplicate']+=1;continue
                    lead=Lead(business_name=rec['business_name'],website=rec['website'],category=category,city=rec['location'],country=country,
                        phone=rec.get('business_phone') or None,email=rec.get('business_email') or None,decision_maker_name=rec['name'],decision_maker_title=rec['decision_maker_title'],
                        decision_maker_email=rec['decision_maker_email'],decision_maker_phone=rec['decision_maker_phone'],linkedin_profile='\n'.join(rec['socials']) or None,
                        source='contact_first_v6',scrape_job_id=job_id,source_urls='\n'.join(dict.fromkeys([rec['source'],rec['role_source']]+[e['source_url'] for e in checks['contact_evidence'].values()])),
                        research_status='completed',status='new',hiring_status='Unknown',notes='Independent local estate agency partner; serves '+rec['location']+'.',research_completed_at=dt.datetime.utcnow())
                    contact=contact_assess(lead,checks);full=assess(lead,checks)
                    checks['contact_quality_v6']=contact;checks['qualification']=full
                    checks['contact_quality']=assess(lead,{**checks,'duplicate':None})
                    checks['new_export_eligible']=contact['status']=='contact_qualified'
                    lead.qualification_status='qualified' if full['status']=='qualified' else contact['status']
                    lead.qualification_reason='; '.join(full['reasons'] if lead.qualification_status=='qualified' else contact['reasons']+['Full enrichment: '+'; '.join(full['reasons'])])
                    lead.research_checks=json.dumps(checks,ensure_ascii=False)
                    lead.research_sources=json.dumps(lead.source_urls.splitlines(),ensure_ascii=False)
                    db.add(lead);db.flush()
                    from research.evidence_ledger import save_live
                    save_live(db,lead,checks)
                    current.update(keys);count['saved']+=1
                    count['qualified']+=int(lead.qualification_status=='qualified')
                    count['contact_qualified']+=int(lead.qualification_status in ('qualified','contact_qualified'))
                    count['social']+=bool(rec.get('socials'))
                    count['business_phone']+=bool(rec.get('business_phone'))
                    count['business_email']+=bool(rec.get('business_email'))
                payload=json.loads(job.task_payload or '{}')
                old_count=db.query(Lead).filter_by(scrape_job_id=job_id).count()
                job.leads_found=count['qualified'] if mode=='qualified' else count['contact_qualified']
                payload.update({'qualified_count':count['qualified'],'contact_qualified_count':count['contact_qualified'],'coverage':dict(count),'elapsed_seconds':round(time.monotonic()-started,2)})
                job.task_payload=json.dumps(payload);job.progress=min(99,50+50*(offset+len(batch))/max(len(selected),1));db.commit()
            if mode=='qualified' and count['qualified']>=limit:break
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if job and job.status=='running':
                rows=db.query(Lead).filter_by(scrape_job_id=job_id).all()
                qc=sum(r.qualification_status=='qualified' for r in rows);cc=sum(r.qualification_status in ('qualified','contact_qualified') for r in rows)
                payload=json.loads(job.task_payload or '{}');payload.update({'qualified_count':qc,'contact_qualified_count':cc,'elapsed_seconds':round(time.monotonic()-started,2),'coverage':dict(count),'paid':False})
                job.leads_found=qc if mode=='qualified' else cc;job.task_payload=json.dumps(payload)
                job.error_message=None if job.leads_found>=limit else f'{job.leads_found}/{limit} target reached; sources exhausted, duplicates excluded, incomplete fields not invented.'
                job.status='completed';job.progress=100;job.completed_at=dt.datetime.utcnow();db.commit()
    except Exception as exc:
        with SessionLocal() as db:
            job=db.get(ScrapeJob,job_id)
            if job and job.status not in ('cancelled','paused'):
                job.status='failed';job.error_message='V6 research stopped: '+type(exc).__name__;job.completed_at=dt.datetime.utcnow();db.commit()

def run(job_id):asyncio.run(run_async(job_id))
