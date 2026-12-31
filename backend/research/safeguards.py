"""Shared access and telephone checks. No network or database operations."""
from datetime import datetime, timezone
from urllib.parse import urlsplit
import re

# Keep legacy parsers for historical evidence. Never request these sites.
HELD = {
    'britishmadeclothing.co.uk': 'https://www.britishmadeclothing.co.uk/terms-of-service',
    'exp.uk.com': 'https://www.agnt.inc/terms-of-service',
    'expuk.com': 'https://www.agnt.inc/terms-of-service',
    'expworldholdings.com': 'https://www.agnt.inc/terms-of-service',
    'agnt.inc': 'https://www.agnt.inc/terms-of-service',
}


def permitted_url(url):
    """Baseline denial list. Individual adapters still require positive permission."""
    try:
        u = urlsplit(str(url))
        domain = (u.hostname or '').encode('idna').decode('ascii').lower().rstrip('.')
        return bool(u.scheme in ('https', 'http') and domain and not u.username
                    and not u.password and '%' not in domain and '\\' not in str(url)
                    and not any(domain == h or domain.endswith('.' + h) for h in HELD))
    except (ValueError, UnicodeError):
        return False


def check_request(request):
    """HTTPX request hook runs again on every redirect."""
    if not permitted_url(str(request.url)):
        raise ValueError('Automated research denied for this source')


def fresh(stamp, days=30):
    try:
        when = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
        if when.tzinfo is None:
            return False
        return 0 <= (datetime.now(timezone.utc) - when).total_seconds() <= days * 86400
    except (ValueError, TypeError, OverflowError):
        return False


LIMITED = re.compile(
    r'\b(?:privacy|data protection|dpo|complaints?|emergenc\w*|crisis|safeguarding|'
    r'personal (?:number|phone|mobile)|private (?:number|phone|mobile)|'
    r'referrals?|patients? only|appointments? only|out.of.hours|accessibility|'
    r'applicants?|recruitment only|job applications?|fax|helpline|support only|'
    r'no (?:sales|marketing|cold) calls?|do not call)\b', re.I)


def suitable(number, context='', direct=False):
    """Expects domestic normalised UK digits. Exceptional ranges need review."""
    pattern = r'0(?:[12]\d{9}|7[1-5789]\d{8})' if direct else r'0(?:[12]\d{9}|3[0347]\d{8}|7[1-5789]\d{8}|80[08]\d{7})'
    return bool(re.fullmatch(pattern, number or '') and len(set(number[1:]))>1
                and not LIMITED.search(str(context)))
