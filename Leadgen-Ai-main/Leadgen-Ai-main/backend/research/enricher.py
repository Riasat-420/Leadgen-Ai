"""Conservative, evidence-backed website enrichment for business leads."""

import datetime as dt
import json
import re
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from config import FIRECRAWL_API_KEY, FIRECRAWL_API_URL, RESEARCH_TIMEOUT_SECONDS

EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
TITLE_RE = re.compile(
    r"\b(Founder|Owner|Director|Managing Director|Principal|Licensee|CEO|Partner|"
    r"Operations Director|Sales Director|Marketing Director|HR Director|Hiring Manager|"
    r"Office Manager|Practice Manager)\b", re.I,
)
HIRING_RE = re.compile(
    r"\b(Sales|Business Development|SDR|BDM|Marketing|Digital Marketing|Lead Generation|"
    r"Admin|HR|Recruitment|Customer Support|Virtual Assistant|Operations)\b", re.I,
)
SOCIAL_HOSTS = {"linkedin.com": "LinkedIn", "instagram.com": "Instagram", "facebook.com": "Facebook",
                "x.com": "X", "twitter.com": "X", "tiktok.com": "TikTok", "youtube.com": "YouTube"}


def _clean_url(url: str) -> str:
    return url.split("#", 1)[0].rstrip("/")


def _social_label(url: str):
    host = urlparse(url).netloc.lower().removeprefix("www.")
    for domain, label in SOCIAL_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return label
    return None


def _firecrawl(url: str) -> dict:
    if not FIRECRAWL_API_KEY:
        return {}
    try:
        response = httpx.post(
            f"{FIRECRAWL_API_URL.rstrip('/')}/scrape",
            headers={"Authorization": f"Bearer {FIRECRAWL_API_KEY}"},
            json={"url": url, "formats": ["markdown", "links"]},
            timeout=RESEARCH_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = response.json().get("data", response.json())
        return {"text": data.get("markdown", ""), "links": data.get("links", [])}
    except Exception as exc:
        return {"error": f"Firecrawl unavailable: {type(exc).__name__}"}


def _fetch(url: str, use_firecrawl: bool, browser_fallback: bool) -> dict:
    """HTTP -> BeautifulSoup -> optional Playwright fallback."""
    if use_firecrawl:
        fire = _firecrawl(url)
        if fire.get("text") or fire.get("links"):
            return fire
    try:
        response = httpx.get(url, headers={"User-Agent": "LeadGenAIResearch/1.0"},
                             follow_redirects=True, timeout=RESEARCH_TIMEOUT_SECONDS)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        links = [urljoin(str(response.url), a.get("href")) for a in soup.select("a[href]")]
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return {"text": soup.get_text(" ", strip=True), "links": links,
                "html": response.text, "url": str(response.url)}
    except Exception as exc:
        if browser_fallback:
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=int(RESEARCH_TIMEOUT_SECONDS * 1000))
                    result = {"text": page.inner_text("body"), "links": page.eval_on_selector_all("a[href]", "els => els.map(a => a.href)"), "html": page.content(), "url": page.url}
                    browser.close()
                    return result
            except Exception:
                pass
        return {"text": "", "links": [], "error": f"HTTP unavailable: {type(exc).__name__}"}


def _person_contact_from_page(page: dict, url: str) -> dict:
    """Extract a person and contact details from one public profile block.

    Email and phone are accepted as direct only when they occur in the same
    DOM block as the named person and decision-maker title.
    """
    html = page.get("html", "")
    if not html:
        return {}
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select("article, li, section, div"):
        text = node.get_text(" ", strip=True)
        title = TITLE_RE.search(text)
        if not title or len(text) > 900:
            continue
        # Prefer explicit heading/name elements in the same card.
        candidates = []
        for name_node in node.select("h1, h2, h3, h4, strong, b"):
            value = name_node.get_text(" ", strip=True)
            if re.fullmatch(r"[A-Z][A-Za-z'’-]+(?:\s+[A-Z][A-Za-z'’-]+){1,3}", value):
                candidates.append(value)
        if not candidates:
            candidates = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b", text)
        name = next((x for x in candidates if x.lower() not in {"about us", "contact us", "meet our"}), "")
        if not name:
            continue
        emails = [a.get("href", "")[7:] for a in node.select('a[href^="mailto:"]')]
        phones = [a.get("href", "")[4:] for a in node.select('a[href^="tel:"]')]
        if not emails:
            emails = EMAIL_RE.findall(text)
        if not phones:
            phones = PHONE_RE.findall(text)
        return {
            "decision_maker_name": name,
            "decision_maker_title": title.group(0),
            "decision_maker_email": emails[0].strip() if emails else "",
            "decision_maker_phone": phones[0].strip() if phones else "",
            "evidence": f"{name} — {title.group(0)} and public contact block found on {url}",
            "source_url": url,
        }
    return {}


def enrich_business(data: dict, *, enrich_decision_makers=True, detect_hiring=True,
                    find_social_links=True, use_firecrawl=False, browser_fallback=True) -> dict:
    """Return only public evidence found on the official site and linked public pages."""
    result = dict(data)
    result.setdefault("contact_type", "Needs verification")
    result.setdefault("hiring_status", "Unknown")
    result.setdefault("source_urls", [])
    result.setdefault("research_evidence", [])
    website = data.get("website")
    if not website or not website.startswith(("http://", "https://")):
        result["caller_name"] = data.get("caller_name") or ""
        result["contact_type"] = "Agency fallback" if data.get("phone") or data.get("email") else "Needs verification"
        return result

    base = f"{urlparse(website).scheme}://{urlparse(website).netloc}"
    pages = [(website, _fetch(website, use_firecrawl, browser_fallback))]
    links = pages[0][1].get("links", [])
    keywords = ("about", "team", "leadership", "contact", "career", "job", "vacan", "recruit")
    for link in links:
        if len(pages) >= 7 or urlparse(link).netloc != urlparse(website).netloc:
            continue
        if any(word in link.lower() for word in keywords) and _clean_url(link) not in {_clean_url(p[0]) for p in pages}:
            pages.append((link, _fetch(link, use_firecrawl, browser_fallback)))

    emails, phones, socials, evidence, source_urls = [], [], [], [], []
    for url, page in pages:
        text = page.get("text", "")
        if text:
            source_urls.append(url)
        emails.extend(EMAIL_RE.findall(text))
        phones.extend(PHONE_RE.findall(text))
        for link in page.get("links", []):
            label = _social_label(link)
            if label:
                socials.append(f"{label}: {_clean_url(link)}")
        if enrich_decision_makers:
            person = _person_contact_from_page(page, url)
            if person and not result.get("decision_maker_name"):
                result.update({k: v for k, v in person.items() if k not in ("evidence", "source_url")})
                evidence.append(person["evidence"])
                source_urls.append(person["source_url"])
            match = TITLE_RE.search(text)
            if match:
                before = text[max(0, match.start() - 80):match.start()]
                names = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b", before)
                if names and not result.get("decision_maker_name"):
                    result["decision_maker_name"] = names[-1]
                    result["decision_maker_title"] = match.group(0)
                    evidence.append(f"{names[-1]} — {match.group(0)} found on {url}")
        if detect_hiring and any(HIRING_RE.search(text) for _ in [0]) and any(word in url.lower() for word in ("career", "job", "vacan", "recruit")):
            role = HIRING_RE.search(text).group(0)
            result.update(hiring_status="Hiring", hiring_role=role, hiring_source_url=url,
                          hiring_found_at=dt.datetime.utcnow(), hiring_evidence=f"Public hiring page found: {url}")

    emails = list(dict.fromkeys(e for e in emails if not e.lower().endswith((".png", ".jpg"))))
    phones = list(dict.fromkeys(p.strip() for p in phones))
    socials = list(dict.fromkeys(socials))
    if not result.get("email") and emails:
        result["email"] = emails[0]
    if not result.get("phone") and phones:
        result["phone"] = phones[0]
    if result.get("decision_maker_name"):
        result["caller_name"] = result["decision_maker_name"]
        result["contact_type"] = "Direct" if result.get("decision_maker_email") or result.get("decision_maker_phone") else "Needs verification"
        if result["contact_type"] == "Direct":
            result["verification_status"] = "Public official-site contact"
    else:
        result["caller_name"] = result.get("caller_name") or data.get("business_name", "")
        result["contact_type"] = "Agency fallback" if result.get("email") or result.get("phone") else "Needs verification"
    result["social_links"] = " ".join(socials)
    result["source_urls"] = list(dict.fromkeys(source_urls + ([data.get("maps_url")] if data.get("maps_url") else [])))
    result["research_evidence"] = evidence
    result["last_verified_at"] = dt.datetime.utcnow()
    return result
