"""Robots-aware, no-API-key research of official clinic websites from a CSV."""
import argparse
import csv
import datetime as dt
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "NSOL-BPO-Lead-Research/1.0 (+public business research; respects robots.txt)",
    "Accept": "text/html,application/xhtml+xml",
}
FIELDS = [
    "Company Name", "Company Website", "Business Email", "Business Phone",
    "Decision-maker Name", "Decision-maker Job Title", "Decision-maker Email",
    "Decision-maker Phone", "LinkedIn Profile", "Note",
    "Hiring Status (Hiring / Not Hiring / Unknown)",
]
PAGE_TERMS = re.compile(
    r"about|team|staff|people|management|director|owner|practice|clinic|contact|"
    r"career|vacanc|jobs|work-with-us|meet-the-team|our-people",
    re.I,
)
ROLE_TERMS = re.compile(
    r"owner|founder|principal dentist|practice manager|clinic director|clinic manager|"
    r"operations manager|managing director|director|registered manager|lead clinician|"
    r"practice principal|optometrist|dentist|physiotherapist|podiatrist",
    re.I,
)
GENERIC_EMAIL_LOCAL = {
    "info", "contact", "hello", "enquiries", "enquiry", "reception", "admin",
    "office", "appointments", "booking", "bookings", "practice", "clinic", "team",
    "support", "mail", "sales", "general",
}
DIRECT_PHONE_LABEL = re.compile(r"direct\s+(?:business\s+)?(?:phone|number|line)|business\s+mobile|work\s+mobile", re.I)
PERSON = re.compile(
    r"\b(?:Dr\.?|Mr\.?|Mrs\.?|Ms\.?|Miss)\s+[A-Z][A-Za-z'’-]+"
    r"(?:\s+[A-Z][A-Za-z'’-]+){0,2}\b"
)
EMAIL = re.compile(r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+44|0)\s?(?:\d[\s().-]?){9,11}\d(?!\w)")


def clean_text(value):
    return re.sub(r"\s+", " ", value or "").strip()


def normalized_url(value):
    value = (value or "").strip()
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parts = urlparse(value)
    if not parts.hostname:
        return ""
    return value


def get_robots(client, base_url):
    parts = urlparse(base_url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    parser = RobotFileParser(robots_url)
    try:
        response = client.get(robots_url)
    except httpx.HTTPError as exc:
        return None, f"robots.txt could not be checked ({type(exc).__name__})"
    if response.status_code in (401, 403):
        return None, f"robots.txt returned {response.status_code}; skipped domain"
    if response.status_code == 404:
        parser.parse([])
    elif response.status_code >= 400:
        return None, f"robots.txt returned {response.status_code}; skipped domain"
    else:
        parser.parse(response.text.splitlines())
    return parser, ""


def page_links(soup, current_url, hostname, robots, agent):
    links = []
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "").strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        target = urldefrag(urljoin(current_url, href))[0]
        parts = urlparse(target)
        if parts.scheme not in ("http", "https") or parts.hostname != hostname:
            continue
        label = clean_text(anchor.get_text(" ", strip=True))
        if PAGE_TERMS.search(parts.path + " " + label) and robots.can_fetch(agent, target):
            links.append(target)
    return list(dict.fromkeys(links))


def person_evidence(soup):
    found = []
    blocks = soup.find_all(["article", "li", "section"])
    blocks += soup.find_all(["div"], class_=re.compile(r"team|staff|people|doctor|dentist|profile|member|card", re.I))
    for block in blocks:
        text = clean_text(block.get_text(" ", strip=True))
        if not text or len(text) > 2400:
            continue
        people = list(dict.fromkeys(PERSON.findall(text)))
        if len(people) != 1:
            continue
        role_match = ROLE_TERMS.search(text)
        if not role_match:
            continue
        name = people[0]
        role = clean_text(role_match.group(0))
        emails = [email for email in dict.fromkeys(EMAIL.findall(text))
                  if email.rsplit("@", 1)[0].casefold() not in GENERIC_EMAIL_LOCAL]
        phones = list(dict.fromkeys(PHONE.findall(text))) if DIRECT_PHONE_LABEL.search(text) else []
        found.append({"name": name, "role": role, "emails": emails, "phones": phones})
    unique = {}
    for item in found:
        unique[(item["name"].casefold(), item["role"].casefold())] = item
    return list(unique.values())


def research_row(client, source_row, delay):
    row = {key: (source_row.get(key) or "").strip() for key in FIELDS}
    original_note = row["Note"]
    website = normalized_url(row["Company Website"])
    if not website:
        row["Note"] = (original_note + " | Site research: no valid website supplied.").strip(" |")
        return row

    parts = urlparse(website)
    base = f"{parts.scheme}://{parts.netloc}"
    hostname = parts.hostname
    agent = HEADERS["User-Agent"].split(" ", 1)[0]
    robots, robots_error = get_robots(client, base)
    if not robots:
        row["Note"] = (original_note + f" | Site research skipped: {robots_error}.").strip(" |")
        return row

    initial = urldefrag(website)[0]
    if not robots.can_fetch(agent, initial):
        row["Note"] = (original_note + " | Site research skipped: robots.txt disallows homepage.").strip(" |")
        return row

    pages = []
    pending = [initial]
    seen = set()
    people = []
    vacancies = []
    business_emails = []
    site_phone = ""
    failures = []
    while pending and len(pages) < 8:
        url = pending.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            response = client.get(url)
            time.sleep(delay)
        except httpx.HTTPError as exc:
            failures.append(f"{url} ({type(exc).__name__})")
            continue
        if response.status_code != 200 or "text/html" not in response.headers.get("content-type", "").lower():
            continue
        final = urlparse(str(response.url))
        if final.hostname != hostname:
            continue
        soup = BeautifulSoup(response.text, "html.parser")
        text = clean_text(soup.get_text(" ", strip=True))
        page_url = str(response.url)
        pages.append(page_url)
        business_emails.extend(EMAIL.findall(response.text))
        phones = PHONE.findall(text)
        if phones and not site_phone:
            site_phone = phones[0]
        people.extend(person_evidence(soup))
        page_hint = (urlparse(page_url).path + " " + (soup.title.get_text(" ", strip=True) if soup.title else "")).lower()
        if re.search(r"career|vacanc|jobs|work-with-us", page_hint):
            if re.search(r"current vacancies|open positions|we are hiring|join our team|apply now|vacancy", text, re.I):
                vacancies.append(page_url)
            elif re.search(r"no vacancies|no current vacancies|no positions available", text, re.I):
                vacancies.append("NO_VACANCY:" + page_url)
        for link in page_links(soup, page_url, hostname, robots, agent):
            if link not in seen and link not in pending:
                pending.append(link)

    people_by_name = {}
    for person in people:
        people_by_name.setdefault(person["name"].casefold(), person)
    if not row["Decision-maker Name"] and people_by_name:
        person = next(iter(people_by_name.values()))
        row["Decision-maker Name"] = person["name"]
        row["Decision-maker Job Title"] = person["role"]
        # Only attribute direct details if a single named person and the same page block contains them.
        if len(people_by_name) == 1:
            if len(person["emails"]) == 1:
                row["Decision-maker Email"] = person["emails"][0]
            if len(person["phones"]) == 1:
                row["Decision-maker Phone"] = person["phones"][0]
    elif row["Decision-maker Name"]:
        matching = [p for p in people if p["name"].casefold() == row["Decision-maker Name"].casefold()]
        if len(matching) == 1:
            person = matching[0]
            if not row["Decision-maker Job Title"]:
                row["Decision-maker Job Title"] = person["role"]
            if not row["Decision-maker Email"] and len(person["emails"]) == 1:
                row["Decision-maker Email"] = person["emails"][0]
            if not row["Decision-maker Phone"] and len(person["phones"]) == 1:
                row["Decision-maker Phone"] = person["phones"][0]

    if not row["Business Email"]:
        emails = list(dict.fromkeys(e.lower() for e in business_emails))
        domain_emails = [e for e in emails if e.rsplit("@", 1)[-1].endswith(hostname.removeprefix("www."))]
        if domain_emails:
            row["Business Email"] = domain_emails[0]
    if not row["Business Phone"] and site_phone:
        row["Business Phone"] = site_phone

    current_hiring = (row["Hiring Status (Hiring / Not Hiring / Unknown)"] or "Unknown").casefold()
    if current_hiring == "unknown":
        if any(not item.startswith("NO_VACANCY:") for item in vacancies):
            row["Hiring Status (Hiring / Not Hiring / Unknown)"] = "Hiring"
        elif vacancies:
            row["Hiring Status (Hiring / Not Hiring / Unknown)"] = "Not Hiring"

    checked = dt.datetime.now().strftime("%d-%b-%Y")
    evidence = [f"Official-site research checked {checked}; pages reviewed: {', '.join(pages)}"]
    if people_by_name:
        evidence.append("Explicit staff evidence: " + "; ".join(f"{p['name']} — {p['role']}" for p in people_by_name.values()))
    if vacancies:
        evidence.append("Careers evidence: " + "; ".join(v.replace("NO_VACANCY:", "No vacancy stated at ") for v in vacancies))
    if failures:
        evidence.append("Page errors: " + "; ".join(failures[:3]))
    row["Note"] = " | ".join(part for part in [original_note, *evidence] if part)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_csv", type=Path)
    parser.add_argument("output_csv", type=Path)
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds between page requests (default: 1.5)")
    args = parser.parse_args()
    if args.delay < 1.0:
        parser.error("--delay must be at least 1 second")
    with args.input_csv.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or any(field not in reader.fieldnames for field in FIELDS):
            parser.error("Input must have the exact 11 lead-sheet headers")
        rows = list(reader)
    results = []
    with httpx.Client(timeout=15, follow_redirects=True, headers=HEADERS, verify=True) as client:
        for index, row in enumerate(rows, start=1):
            print(f"[{index}/{len(rows)}] Researching {row.get('Company Name', '').strip()} ...", flush=True)
            try:
                results.append(research_row(client, row, args.delay))
            except Exception as exc:
                failed = {field: (row.get(field) or "").strip() for field in FIELDS}
                failed["Note"] += f" | Site research error: {type(exc).__name__}."
                results.append(failed)
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    print(f"Saved {len(results)} rows to {args.output_csv}")


if __name__ == "__main__":
    main()
