"""Previously productive public directory adapters. No bypass of access limits."""
import re
from bs4 import BeautifulSoup
from research.qualification import company_match,norm,email,phone,host,shared_email
from research.contact_v6 import named_mail,refresh_contact_card,SOURCES
HEALTH={'thepracticerooms.co.uk','citytherapyrooms.co.uk','cardifftherapyrooms.co.uk','baytherapycentre.com','re-vision.org.uk'}
ESTATE={'exp.uk.com':'exp','expuk.com':'exp','thelettingexperts.co.uk':'tle','hortons.co':'hortons','theavenue.co.uk':'avenue','kwuk.com':'kw'}
OTHER_DIRECTORY={'fineandcountry.co.uk','fineandcountry.com','chartwellnoble.co.uk','thepropertyexperts.co.uk','huttonsandpartners.com','aiba.co.uk','remax.co.uk','nfrc.co.uk','ricsfirms.com','propertymark.co.uk','therequirementlist.com','industrialagentssociety.com'}
def professional_card(page,lead):
    if host(page.get('url')) not in HEALTH:return None
    name=str(getattr(lead,'decision_maker_name','') or '').strip()
    known_email=email(getattr(lead,'decision_maker_email',None));known_phone=phone(getattr(lead,'decision_maker_phone',None),'UK')
    if not name or not page.get('html'):return None
    soup=BeautifulSoup(page['html'],'lxml')
    if soup.select_one('input[type=password]'):return None
    main=soup.select_one('main') or soup.select_one('article') or soup
    anchors=[]
    for t in main.find_all(['h1','h2','h3','h4','h5','p','strong','b','a','span']):
        txt=t.get_text(' ',strip=True)
        if len(txt)<=120 and company_match(name,txt):anchors.append(t)
        elif t.name=='a' and known_email and email(str(t.get('href',''))[7:].split('?')[0])==known_email:anchors.append(t)
    matches=[]
    for t in anchors[:12]:
        for p in [t,*list(t.parents)[:5]]:
            if p.name in ('body','html','footer','header','nav','main'):break
            txt=p.get_text(' ',strip=True)
            if len(txt)>1800:break
            if not company_match(name,txt) or p.select_one('footer,header,nav'):continue
            if re.search(r'\b(?:emergency|crisis|urgent|safeguarding|privacy|complaints|referral only)\b',txt,re.I):continue
            mails={email(a['href'][7:].split('?')[0]) for a in p.select('a[href^="mailto:"]')}-{''}
            mails|={email(m) for m in re.findall(r'[A-Za-z0-9.!#$%&*+/=?^_|~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',txt)}-{''}
            if len(mails)!=1:continue
            m=next(iter(mails))
            if shared_email(m) or not (m==known_email or named_mail(m,name)):continue
            nums={phone(a['href'][4:].split('?')[0],'UK') for a in p.select('a[href^="tel:"]')}-{''}
            nums|={phone(v,'UK') for v in re.findall(r'(?:\+44\s*(?:\(0\)\s*)?|0)[127][\s().\d-]{8,17}\d',txt)}-{''}
            nums={x for x in nums if re.fullmatch(r'0(?:[12]\d{9}|7[1-5789]\d{8})',x)}
            direct=''
            if known_phone and known_phone in nums:direct=known_phone
            elif len(nums)==1 and (re.search(r'\b(?:mobile|telephone|phone|call)\b',txt,re.I) or p.select_one('a[href^="tel:"]')):direct=next(iter(nums))
            if direct and direct==phone(getattr(lead,'phone',None),'UK'):direct=''
            matches.append({'email':m,'phone':direct,'excerpt':txt[:300]});break
    # Actual Bay Therapy and Re-Vision markup places the named heading
    # outside the contact-list wrapper. For an already known exact email,
    # validate its nearest preceding provider heading and bounded list.
    if known_email and host(page.get('url')) in {'baytherapycentre.com','re-vision.org.uk'}:
        tag='h2' if host(page.get('url'))=='baytherapycentre.com' else 'h5'
        for a in main.select('a[href^="mailto:"]'):
            if email(a['href'][7:].split('?')[0])!=known_email:continue
            previous=a.find_all_previous(tag,limit=2)
            if not any(company_match(name,t.get_text(' ',strip=True)) for t in previous):continue
            box=a.find_parent('ul') or a.find_parent('li')
            if not box:continue
            txt=box.get_text(' ',strip=True)
            if len(txt)>1000 or re.search(r'\\b(?:emergency|crisis|urgent|safeguarding|privacy|complaints|referral only)\\b',txt,re.I):continue
            mails={email(x['href'][7:].split('?')[0]) for x in box.select('a[href^="mailto:"]')}-{''}
            if mails!={known_email}:continue
            nums={phone(v,'UK') for v in re.findall(r'(?:\\+44\\s*(?:\\(0\\)\\s*)?|0)[127][\\s().\\d-]{8,17}\\d',txt)}-{''}
            nums|={phone(x['href'][4:].split('?')[0],'UK') for x in box.select('a[href^="tel:"]')}-{''}
            direct=known_phone if known_phone and known_phone in nums else ''
            # This fallback reconfirms the saved route only. An alternative
            # phone from a listing is a candidate, not a new attributed dial.
            matches.append({'email':known_email,'phone':direct,'excerpt':txt[:300]})
    mails={m['email'] for m in matches};nums={m['phone'] for m in matches if m['phone']}
    if len(mails)!=1 or len(nums)>1:return None
    return {'email':next(iter(mails)),'phone':next(iter(nums),'') ,'excerpt':max(matches,key=lambda m:bool(m['phone']))['excerpt']}
async def estate_refresh(lead,rows):
    seen=set()
    for row in rows:
        u=row.source_url;kind=ESTATE.get(host(u))
        if not kind or kind in seen or row.field not in ('decision_maker_name','decision_maker_email','decision_maker_phone'):continue
        seen.add(kind)
        src={'source':u,'query':str(getattr(lead,'decision_maker_name','') or '')}
        if kind=='exp':src['source']=SOURCES['exp'][1]
        prior={'source_adapter':kind,'source_record':src,'fit':{'requested_country':'UK','requested_city':'UK'}}
        rec=await refresh_contact_card(lead,prior)
        if rec:return kind,rec
    return None
