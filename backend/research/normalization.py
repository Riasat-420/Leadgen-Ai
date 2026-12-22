import re
from urllib.parse import urlsplit


def normalized_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def canonical_domain(value: str) -> str:
    if not value:
        return ""
    raw = value if "://" in value else "https://" + value
    host = (urlsplit(raw).hostname or "").casefold().removeprefix("www.")
    return host


def normalized_phone(value: str) -> str:
    return re.sub(r"\D+", "", value or "")[-10:]


def identity_keys(lead) -> set[str]:
    keys = set()
    if normalized_name(lead.business_name):
        keys.add("name:" + normalized_name(lead.business_name))
    if canonical_domain(lead.website):
        keys.add("domain:" + canonical_domain(lead.website))
    if normalized_phone(lead.phone):
        keys.add("phone:" + normalized_phone(lead.phone))
    return keys
