"""Evidence-based, free-first lead qualification. Fail closed on missing fields."""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit
from research.niche_profiles import get_profile
from research.safeguards import suitable, fresh

QUALIFICATION_VERSION = 5

UK = {"uk","gb","united kingdom","england","scotland","wales","northern ireland"}
ROLE = re.compile(r"\b(?:owner|proprietor|founder|director|manager|chief|ceo|president|partner|principal|broker|head of)\b", re.I)
ROLE_MAIL = re.compile(r"^(?:info|hello|contact|sales|enquiries|inquiries|office|admin|support|reception|team|customerservice|lettings|accounts|marketing|jobs|careers|help|bookings|general|service)(?:[._+-].*)?$", re.I)
EMAIL = re.compile(r"^[A-Z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}$", re.I)
NICHES = {
    "real estate": r"\b(?:estate agents?|estate agenc(?:y|ies)|real estate|realtors?|realty|lettings?|property (?:management|agents?|agency|advisers?|consultants?|sales)|chartered surveyors?|commercial property|land agents?)\b",
    "ecommerce": r"\b(?:e[- ]?commerce|online (?:shop|store|retail|retailer|shopping)|add to (?:cart|basket)|checkout|shop now|shopping basket)\b",
    "healthcare": r"\b(?:healthcare|health care|care home|home ?care|domiciliary care|dental|dentist|clinic|physiotherapy|medical practice|gp practice|occupational health|care provider)\b",
    "logistics": r"\b(?:logistics|haulage|freight|courier|transport services|fulfil+ment|warehousing|3pl|pallet delivery)\b",
    "recruitment": r"\b(?:recruitment|recruiting|staffing|employment agency|talent acquisition|executive search)\b",
    "digital agency": r"\b(?:digital (?:marketing|agency)|seo|ppc|web design|social media marketing|performance marketing)\b",
    "sales and marketing": r"\b(?:sales outsourcing|lead generation|appointment setting|telemarketing|b2b marketing|sales consultancy|sales enablement|marketing agency|public relations)\b",
    "it and software": r"\b(?:software|managed it|it support|cybersecurity|saas|cloud services|technology consulting|software development)\b",
    "interior design": r"\b(?:interior design|interior designer|interior architecture|interior styling)\b",
    "cleaning": r"\b(?:commercial cleaning|cleaning services|facilities management|office cleaning)\b",
    "accounting": r"\b(?:accountancy|accountants?|bookkeeping|tax advisory|accounting services)\b",
    "roofing": r"\b(?:roofing contractors?|roofers?|roof repairs?|roof replacements?|roof installation|re[- ]roofing|flat roofing|roofing services)\b",
}
ALIASES = {
    "real estate": ("estate agent","realtor","real estate","property management","letting","property agent"),
    "ecommerce": ("ecommerce","e-commerce","online retail","online shop"),
    "healthcare": ("healthcare","care home","home care","dent","clinic","physio","medical","gp practice"),
    "logistics": ("logistics","courier","haulage","freight","fulfil","warehouse","3pl","pallet"),
    "recruitment": ("recruit","staffing","employment agency"),
    "digital agency": ("digital agenc","digital market","seo","ppc","web design"),
    "sales and marketing": ("sales and marketing","sales & marketing","b2b marketing","telemarketing","lead generation","sales outsourcing"),
    "it and software": ("it and software","it & software","it services","software","cybersecurity","managed it"),
    "interior design": ("interior design",),
    "cleaning": ("cleaning","facilities management"),
    "accounting": ("accounting","accountancy","bookkeeping"),
    "roofing": ("roofer","roofing contractor","roofing service","roof repair","roofing"),
}

def norm(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))

def name_match(a,b):
    return bool(norm(a) and norm(a)==norm(b))

def phone(value,country=""):
    raw=str(value or "").strip()
    raw=re.split(r"\b(?:ext(?:ension)?|x)\s*\d+",raw,flags=re.I)[0]
    digits=re.sub(r"\D","",raw)
    if country.lower() in UK:
        if digits.startswith("0044"): digits="0"+digits[4:].lstrip("0")
        elif digits.startswith("44") and len(digits) in (11,12,13): digits="0"+digits[2:].lstrip("0")
        elif len(digits)==10 and digits[0] in "12378": digits="0"+digits
        if not re.fullmatch(r"0[123578]\d{8,9}",digits): return ""
        if len(digits)!=11: return ""
    elif not 7<=len(digits)<=15:
        return ""
    return digits

def email(value):
    value=str(value or "").strip().removeprefix("mailto:").lower()
    return value if EMAIL.fullmatch(value) else ""

def shared_email(value):
    e=email(value)
    return bool(e and ROLE_MAIL.fullmatch(e.split("@")[0]))

def host(value):
    try:
        v=str(value or "")
        return (urlsplit(v if "://" in v else "https://"+v).hostname or "").removeprefix("www.").lower()
    except ValueError: return ""

def valid_source(value):
    try:
        u=urlsplit(str(value or ""))
        return u.scheme in ("http","https") and bool(u.hostname)
    except ValueError: return False

def company_key(value):
    return re.sub(r"\b(?:limited|ltd|plc|llp|inc|llc)\b","",norm(value)).strip()

def company_match(company,text):
    key=company_key(company)
    return bool(len(key)>=4 and re.search(r"(?<!\w)"+re.escape(key)+r"(?!\w)",norm(text)))

def niche_match(requested, text, observed_category=""):
    request=(requested or "").casefold()
    observed=norm(observed_category)
    # A product supplier is not a roofing contractor simply because its
    # catalogue includes the words roofing, installers or contractors.
    if re.search(r"\b(?:roofers?|roofing|roof repair)\b",request):
        if re.search(r"\b(?:roofing supply store|roofing supplies|roofing supplier|roofing merchant|building materials supplier|roofing materials store|roofing manufacturer|wholesaler|hardware store)\b",observed): return False
        if not re.search(NICHES["roofing"],text,re.I): return False
        supplier=bool(re.search(r"\b(?:roofing supplies|roofing merchant|roofing supplier|roofing materials supplier|roofing products supplier|buy roofing materials|add to basket|trade counter)\b",text,re.I))
        contractor=bool(re.search(r"\b(?:we (?:install|repair|replace|fit|undertake)|our (?:roofers|roofing team|installation team)|roof repairs?|roof replacement|roofing contractors?|roofing installation)\b",text,re.I))
        return contractor and not (supplier and not re.search(r"\b(?:we (?:install|repair|replace|fit|undertake)|our (?:roofers|roofing team|installation team))\b",text,re.I))
    if any(a in request for a in ALIASES["real estate"]):
        if re.search(r"\b(?:mortgage broker|mortgage lender|property developer|construction company|housing association|building materials|real estate developer)\b",observed):return False

    for niche, aliases in ALIASES.items():
        if any(a in request for a in aliases):
            return bool(re.search(NICHES[niche],text,re.I))
    policy=get_profile(requested)
    policy_name=policy.get('name','')
    policy_patterns={
        'Finance':r"\b(?:financial (?:advice|adviser|advisor|services|planning)|accountancy|accountants?|bookkeeping|tax advisory|insurance broker|mortgage broker)\b",
        'Plumbing':r"\b(?:plumb(?:er|ers|ing)|pipe repair|leak repair|drainage|heating installation)\b",
        'Electrical':r"\b(?:electrician|electricians|electrical (?:contractor|installation|repair|services)|rewiring|electrical testing)\b",
        'Construction':r"\b(?:construction|building contractors?|builders?|building services|renovations?)\b",
        'HVAC':r"\b(?:hvac|air conditioning|ventilation|heating installation|heating contractors?)\b",
        'Landscaping':r"\b(?:landscaping|landscapers?|landscape gardening|garden maintenance|garden design)\b",
    }
    if policy_name in policy_patterns:
        if re.search(r"\b(?:supplier|merchant|manufacturer|wholesaler|materials store)\b",observed) and policy_name not in ('Finance',):return False
        return bool(re.search(policy_patterns[policy_name],text,re.I))
    tokens=[x for x in norm(requested).split() if len(x)>2 and x not in {"and","the","company","business","services","agencies"}]
    return bool(tokens and all(re.search(r"\b"+re.escape(t.rstrip("s"))+r"\w*\b",text,re.I) for t in tokens))

UK_ADDRESS = re.compile(r"\b(?:United Kingdom|England|Scotland|Wales|Northern Ireland|UK)\b|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b",re.I)
_FOREIGN_END = re.compile(r"(?:^|[,;]\s*|\b)(?:Pakistan|India|Bangladesh|United States(?: of America)?|USA|Canada|Australia|New Zealand|United Arab Emirates|UAE|Saudi Arabia|South Africa|Republic of Ireland|France|Germany|Spain|Italy|Netherlands|Singapore|Malaysia|China|Hong Kong)\s*[,.]?\s*$",re.I)
_FOREIGN_CITY = re.compile(r"\b(?:Islamabad|Rawalpindi|Karachi|Lahore|Dubai|Abu Dhabi|Mumbai|New Delhi|Bangalore|Dhaka)\b",re.I)

def explicit_non_uk_address(address):
    """Only reject definite foreign listing addresses, not an absent address.
    A street name like Pakistan House, London should not become a false rejection.
    """
    text=str(address or '').strip()
    if not text: return False
    if _FOREIGN_END.search(text) or re.search(r"\b(?:Jersey|Guernsey|Isle of Man|Channel Islands)\s*$|\b(?:JE|GY|IM)\d{1,2}\s*\d[A-Z]{2}\b",text,re.I): return True
    return not UK_ADDRESS.search(text) and bool(_FOREIGN_CITY.search(text))

def geo_match(country,city,address,website_text):
    """Use published address or website text, not the requested location stored on a lead."""
    combined=f"{address or ''} {website_text or ''}"
    country=(country or "").lower().strip()
    city=(city or "").strip()
    if country in UK:
        if explicit_non_uk_address(address): return False
        uk=bool(UK_ADDRESS.search(combined))
        if not uk: return False
        if country in {"england","scotland","wales","northern ireland"} and re.search(r"\b"+country+r"\b",combined,re.I) is None:
            # Specific region must be explicitly evidenced unless city also supplies location.
            if not city or city.lower() in UK: return False
    elif country and country not in {"unknown","global","remote"}:
        if not company_match(country,combined): return False
    if city and city.lower() not in UK|{"unknown","global","remote","nationwide","all uk","united kingdom"}:
        return company_match(city,combined) or norm(city) in norm(address)
    return bool(country and country not in {"unknown","global","remote"})

def contact_evidence(lead, result):
    """Only accept page-level business routes and a named contact's own card."""
    country=getattr(lead,"country","") or ""
    values={"business_email":email(getattr(lead,"email",None)),
            "business_phone":phone(getattr(lead,"phone",None),country),
            "decision_maker_email":email(getattr(lead,"decision_maker_email",None)),
            "decision_maker_phone":phone(getattr(lead,"decision_maker_phone",None),country)}
    evidence={}
    excerpts={}
    people=result.get("people",[])
    name=getattr(lead,"decision_maker_name",None)
    for person in people:
        if not name_match(person.get("name"),name) or not ROLE.search(person.get("title","")) or not valid_source(person.get("source")): continue
        if norm(person.get("title"))!=norm(getattr(lead,"decision_maker_title","")):continue
        evidence["decision_maker_name"]=person["source"]
        if person.get("evidence_excerpt"):excerpts["decision_maker_name"]=person["evidence_excerpt"]
        evidence["decision_maker_title"]=person["source"]
        if person.get("evidence_excerpt"):excerpts["decision_maker_title"]=person["evidence_excerpt"]
        if values["decision_maker_email"] and not shared_email(values["decision_maker_email"]) and values["decision_maker_email"]==email(person.get("email")):
            evidence["decision_maker_email"]=person["source"]
            if person.get("evidence_excerpt"):excerpts["decision_maker_email"]=person["evidence_excerpt"]
        if values["decision_maker_phone"] and values["decision_maker_phone"]==phone(person.get("work_phone"),country):
            evidence["decision_maker_phone"]=person["source"]
            if person.get("evidence_excerpt"):excerpts["decision_maker_phone"]=person["evidence_excerpt"]
    for page in result.get("pages",[]):
        url=page.get("url")
        if not valid_source(url): continue
        if values["business_email"] and values["business_email"] in {email(e) for e in page.get("business_emails",[])}:
            evidence["business_email"]=url
            if values["business_email"] in {email(x) for x in page.get("emails",[])}:
                excerpts["business_email"]=values["business_email"]
        if values["business_phone"] and values["business_phone"] in {phone(v,country) for v in page.get("business_phones",[])}:
            evidence["business_phone"]=url
            context=page.get("phone_context",{}).get(values["business_phone"])
            if context:excerpts["business_phone"]=context
    return {k:{"value":values.get(k) or getattr(lead,k,None), "source_url":v, "checked_at":datetime.now(timezone.utc).isoformat(), "basis":"official_website", **({"excerpt":excerpts[k]} if k in excerpts else {})} for k,v in evidence.items()}

def assess(lead, checks):
    reasons=[]
    evidence=checks.get("contact_evidence",{})
    country=getattr(lead,"country","") or ""
    fields={
        "business_email":email(getattr(lead,"email",None)),
        "business_phone":phone(getattr(lead,"phone",None),country),
        "decision_maker_name":getattr(lead,"decision_maker_name",None),
        "decision_maker_title":getattr(lead,"decision_maker_title",None),
        "decision_maker_email":email(getattr(lead,"decision_maker_email",None)),
        "decision_maker_phone":phone(getattr(lead,"decision_maker_phone",None),country),
    }
    policy=get_profile(checks.get("fit",{}).get("requested_category") or getattr(lead,"category",None))
    if policy.get("enabled",True) is False: reasons.append("Niche/region profile is disabled")
    phone_policy=policy.get("phone_policy","dual")
    def proven(key):
        value=fields[key]; item=evidence.get(key,{})
        match=bool(value and str(value).strip().casefold()==str(item.get("value") or "").strip().casefold() and valid_source(item.get("source_url")))
        if match and 'phone' in key:
            match=suitable(value,item.get('excerpt',''),direct=key=='decision_maker_phone')
        if match:
            match=fresh(item.get('checked_at'))
        return match
    required=list(fields)
    # A single attributable route can qualify for Contact, never Full.
    complete=0
    for key in required:
        if not proven(key): reasons.append("Missing verified "+key.replace("_"," "))
        else: complete+=1
    if fields["business_phone"] and fields["business_phone"]==fields["decision_maker_phone"]: reasons.append("Business and decision-maker phones are identical")
    if fields["business_email"] and fields["business_email"]==fields["decision_maker_email"]: reasons.append("Business and decision-maker emails are identical")
    if shared_email(fields["decision_maker_email"]): reasons.append("Decision-maker email is a shared inbox")
    if not ROLE.search(str(fields["decision_maker_title"] or "")): reasons.append("Contact role is not a decision-maker")
    for field,why in (("identity","Company identity not verified on website"),("niche","Requested niche not verified"),("geography","Requested location not verified")):
        if not checks.get("fit",{}).get(field): reasons.append(why)
    if not checks.get("website",{}).get("pages"): reasons.append("Official website not researched")
    if checks.get("pipeline",{}).get("status")=="failed": reasons.append("Research failed")
    if checks.get("refresh",{}).get("status")=="needs_review":reasons.append("Original contact source could not be reconfirmed")
    if checks.get("duplicate"): reasons.append("Duplicate business")
    score=round(100*(complete+sum(int(bool(checks.get("fit",{}).get(k))) for k in ("identity","niche","geography")))/(len(required)+3))
    return {"status":"qualified" if not reasons else "needs_review","score":score,"reasons":reasons or ["All required contact fields, company identity, niche and location verified"],"version":QUALIFICATION_VERSION,"profile":policy['name'],"phone_policy":phone_policy}


# Import only hashed business identity keys from a user-authorized tracker.
# No contact names, emails, or spreadsheet rows are retained by this feature.
def exclusion_keys(name, website, business_phone, country="UK", business_email="", decision_email="", decision_phone=""):
    from hashlib import sha256
    values=[("name",company_key(name)),("domain",host(website)),("phone",phone(business_phone,country)),("phone",phone(decision_phone,country)),("email",email(business_email)),("email",email(decision_email))]
    return {sha256(f"{kind}:{value}".encode()).hexdigest() for kind,value in values if value}

def tracker_exclusions(rows):
    """Rows are a sheet's header followed by cells; tolerate dashboard sheets."""
    rows=iter(rows)
    header=next(rows,())
    def key(v): return re.sub(r"[^a-z0-9]+","",str(v or "").lower())
    lookup={key(v):i for i,v in enumerate(header) if v is not None}
    def find(*names): return next((lookup[n] for n in names if n in lookup),None)
    idx_name=find("companyname","businessname","company","organisation","organization","column1")
    idx_website=find("companywebsite","website","businesswebsite","companyurl")
    idx_phone=find("businessphone","companyphone","phone","telephone")
    idx_email=find("businessemail","companyemail","email")
    idx_dm_email=find("decisionmakeremail","decisionmakerworkemail")
    idx_dm_phone=find("decisionmakerphone","decisionmakerworkphone","decisionmakermobile")
    idx_dm_name=find("decisionmakername","decisionmaker","ownername")
    if idx_name is None or (idx_website is None and idx_phone is None): return set(),0
    out=set(); count=0
    for cells in rows:
        def value(idx):
            return cells[idx] if idx is not None and idx<len(cells) else ""
        name=value(idx_name)
        if not name: continue
        out.update(exclusion_keys(name,value(idx_website),value(idx_phone),business_email=value(idx_email),decision_email=value(idx_dm_email),decision_phone=value(idx_dm_phone)))
        from hashlib import sha256
        person=norm(value(idx_dm_name))
        if person:out.add(sha256(f"person:{person}".encode()).hexdigest())
        for contact in (value(idx_email),value(idx_dm_email)):
            e=email(contact)
            if e.endswith("@expuk.com"):out.add(sha256(("email:"+e.replace("@expuk.com","@exp.uk.com")).encode()).hexdigest())
            if e.endswith("@exp.uk.com"):out.add(sha256(("email:"+e.replace("@exp.uk.com","@expuk.com")).encode()).hexdigest())
        count+=1
    return out,count
