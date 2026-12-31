"""Companies House discovery filters and first-party evidence phrases."""
import re

# SIC codes are search hints only. Narrow broad or overlapping codes by trading-name terms.
RULES = {
    'Real Estate': ('68310', '', r'estate agents?|real estate|lettings?|estate agency|property management'),
    'Ecommerce': ('47910', '', r'add to (?:cart|basket|bag)|buy now|secure checkout'),
    'Roofing': ('43910', '', r'roofing contractors?|roofers?|roof repairs?|roof replacements?|roof installation|re-roofing|flat roofing|roofing services'),
    'Healthcare': ('86210 86220 86230 87100 87300', '', r'care home|home care|domiciliary care|dental practice|dental clinic|medical practice|private clinic|gp practice|nursing home'),
    'Logistics': ('49410 53202 52241 52103', '', r'logistics services|road haulage|freight forwarding|courier services|warehousing|pallet delivery'),
    'Digital Marketing Agencies': ('73110', 'digital|seo|ppc|social media', r'digital marketing agency|seo agency|ppc agency|social media agency|digital agency'),
    'IT & Software': ('62012 62020 62030 62090 58290', '', r'software development|managed it|it support|cybersecurity services|saas|cloud services'),
    'Interior Design': ('74100', 'interiors?|interior design', r'interior design(?:ers?)?|interior architecture|interior styling'),
    'Recruitment Agencies': ('78109 78200', '', r'recruitment agenc(?:y|ies)|recruitment services|staffing agency|employment agency|executive search'),
    'Sales and Marketing': ('73110 82200 70229', 'sales|telemarketing|lead generation|b2b|appointment setting', r'sales outsourcing|outsourced sales|lead generation|appointment setting|telemarketing|b2b marketing|sales consultancy'),
    'Finance': ('69201 69202 66220 66190', '', r'financial advice|financial advisers?|accountancy|accountants?|bookkeeping|insurance brokers?|mortgage brokers?'),
    'Plumbing': ('43220', 'plumb(?:ers?|ing)', r'plumbers?|plumbing services|plumbing contractors?|pipe repair|leak repair'),
    'Electrical': ('43210', '', r'electricians?|electrical contractors?|electrical installation|electrical services|electrical testing'),
    'Construction': ('41201 41202', '', r'construction services|construction company|building contractors?|builders?|building services'),
    'HVAC': ('43220', 'hvac|air conditioning|ventilation|heating|air con', r'hvac|air conditioning|ventilation|heating installation|heating contractors?'),
    'Landscaping': ('81300', '', r'landscaping|landscapers?|landscape gardening|garden maintenance|garden design'),
    'Cleaning': ('81210 81221 81222 81229', '', r'commercial cleaning|cleaning services|office cleaning'),
}


def evidence(category, content):
    if category in RULES:
        return re.search(r'\b(?:'+RULES[category][2]+r')\b', content, re.I)


def matches(name, codes):
    for category, (sic, hint, _) in RULES.items():
        common = codes.intersection(sic.split())
        if common and (not hint or re.search(r'\b(?:'+hint+r')\b', name, re.I)):
            yield category, sorted(common)[0]
