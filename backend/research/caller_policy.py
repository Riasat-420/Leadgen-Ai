"""One first-party evidence decision for research counts, screening and delivery."""
from dataclasses import dataclass
import re
from research.dashboard_quality import _valid_name, _BAD_ROLE, parse_checks
from research.contact_v6 import named_mail, person_keys
from research.niche_profiles import get_profile
from research.qualification import (UK, ROLE, phone, email, norm, host, shared_email,
                                    exclusion_keys, explicit_non_uk_address)
from research.safeguards import fresh, permitted_url, suitable

VERSION = "uk-caller-1"
FIELDS = {"decision_maker_name": "decision_maker_name", "decision_maker_title": "decision_maker_title",
          "business_phone": "phone", "business_email": "email",
          "decision_maker_phone": "decision_maker_phone", "decision_maker_email": "decision_maker_email"}


@dataclass(frozen=True)
class Decision:
    tier: str = 'needs_review'
    reason: str = ''
    phones: tuple = ()
    fields: tuple = ()

    @property
    def eligible(self):
        return bool(self.phones) and not self.reason


def held(lead, checks):
    return bool(getattr(lead,'source',None) == 'google_sheet_import' or lead.qualification_status in ('rejected','duplicate')
                or getattr(lead,'status',None) in ('unsubscribed','do_not_call','rejected','suppressed')
                or checks.get('new_export_eligible') is False
                or any(checks.get(k) for k in ('duplicate','suppressed','do_not_call','opt_out','conflicts',
                                               'retained_agency_quality','prior_delivered_audit'))
                or (checks.get('manual_audit_20261231') or {}).get('result') == 'needs_review'
                or (checks.get('refresh') or {}).get('status') == 'needs_review'
                or (checks.get('pipeline') or {}).get('status') == 'failed')


def identity_keys(lead):
    return (exclusion_keys(lead.business_name, lead.website, lead.phone, 'UK', lead.email,
                           lead.decision_maker_email, lead.decision_maker_phone)
            | person_keys(lead.decision_maker_name, lead.decision_maker_email, lead.decision_maker_phone))


def decide(lead, checks=None):
    """New delivery needs literal identity-bound proof, not just a populated record."""
    c = parse_checks(lead) if checks is None else checks
    if held(lead,c) or lead.research_status != 'completed':
        return Decision(reason='held_or_incomplete')
    if c.get('new_export_eligible') is not True:
        return Decision(reason='not_new')
    if not (lead.business_name and permitted_url(lead.website) and (lead.country or '').lower() in UK
            and not explicit_non_uk_address(lead.address) and not explicit_non_uk_address(lead.city)
            and get_profile(lead.category).get('enabled',True)):
        return Decision(reason='identity_or_location')
    if not all(c.get('fit',{}).get(k) is True for k in ('identity','niche','geography')):
        return Decision(reason='fit')
    if c.get('policy_version')!=VERSION or getattr(lead,'source',None)!='approved_websites':
        return Decision(reason='requires_current_website_review')
    for key in ('identity','niche','geography'):
        proof=c.get('fit_evidence',{}).get(key) or {}
        if (not proof.get('value') or not proof.get('excerpt') or not fresh(proof.get('checked_at'))
                or not permitted_url(proof.get('source_url')) or host(proof.get('source_url'))!=host(lead.website)):
            return Decision(reason='missing_fit_proof')
    if norm(c['fit_evidence']['identity']['value'])!=norm(lead.business_name) or c['fit'].get('requested_category')!=lead.category:
        return Decision(reason='changed_identity')
    name, role = lead.decision_maker_name or '', lead.decision_maker_title or ''
    senior = re.search(r'\b(?:owner|proprietor|founder|director|chief|ceo|partner|principal|head of|branch manager|operations manager|ecommerce manager)\b',role,re.I)
    if not senior or not _valid_name(name) or not ROLE.search(role) or _BAD_ROLE.search(role) or re.search(
            r'\b(former|retired|previous|assistant|deputy|ex-|late|past|interim)\b',role,re.I):
        return Decision(reason='person_or_role')
    ev = c.get('contact_evidence',{})
    verified = []
    numbers = {}
    for field, attr in FIELDS.items():
        item = ev.get(field) or {}
        url = item.get('source_url')
        if not (url in c.get('website',{}).get('urls',[]) and permitted_url(url) and host(url)==host(lead.website) and fresh(item.get('checked_at'))
                and item.get('basis')=='official_website'):
            continue
        value = getattr(lead,attr) or ''
        excerpt = str(item.get('excerpt') or '')
        if 'phone' in field:
            number = phone(value,'UK')
            direct = field == 'decision_maker_phone'
            if not suitable(number,excerpt,direct) or phone(item.get('value'),'UK') != number:
                continue
            literals=re.findall(r'(?:\+44\s*(?:\(0\)\s*)?|0044\s*|0)(?:[\s().-]*\d){9,11}(?!\d)',excerpt)
            if not any(phone(v,'UK')==number for v in literals):
                continue
            if direct and norm(name) not in norm(excerpt):
                continue
            if not direct and not re.search(r'\b(?:office|enquiries|telephone|phone|tel|call|switchboard|contact|reception)\b',excerpt,re.I):
                continue
            numbers[field] = number
        elif 'email' in field:
            if not email(value) or email(value) != email(item.get('value')):
                continue
            if field=='decision_maker_email' and (not named_mail(value,name) or email(value) not in excerpt.lower()):
                continue
            if field=='business_email' and not shared_email(value):
                continue
        elif (norm(value)!=norm(item.get('value')) or norm(name) not in norm(excerpt)
              or norm(role) not in norm(excerpt)):
            continue
        verified.append(field)
    if not {'decision_maker_name','decision_maker_title'}.issubset(verified):
        return Decision(reason='role_proof')
    direct = numbers.get('decision_maker_phone')
    office = numbers.get('business_phone')
    if direct and direct==phone(lead.phone,'UK'):
        return Decision(reason='shared_line')
    if direct:
        tier = 'direct_phone'
        if 'decision_maker_email' in verified:
            tier = 'contact'
            if office and 'business_email' in verified and email(lead.email)!=email(lead.decision_maker_email):
                tier = 'full'
    elif office:
        attempt = c.get('direct_search',{})
        if not (attempt.get('completed') is True and fresh(attempt.get('checked_at'))
                and len(set(attempt.get('pages',[])))>=2):
            return Decision(reason='direct_search_incomplete')
        tier = 'agency_phone'
    else:
        return Decision(reason='phone_proof')
    return Decision(tier, '', tuple(numbers.values()), tuple(verified))
