"""Optional JobSpy adapter for public job-board search.

JobSpy is kept optional because some deployments cannot install its native
HTTP dependencies. The API reports a clear unavailable state in that case.
"""
from typing import Iterable
from config import SCRAPE_PROXY


SUPPORTED_SITES = [
    "linkedin", "indeed", "glassdoor", "zip_recruiter", "seek",
    "naukri", "hellowork", "bayt", "bdjobs",
]


def available() -> bool:
    try:
        import jobspy  # noqa: F401
        return True
    except ImportError:
        return False


def scrape(search_term: str, location: str, sites: Iterable[str], limit: int = 20) -> list[dict]:
    from jobspy import scrape_jobs
    selected = [site for site in sites if site in SUPPORTED_SITES] or SUPPORTED_SITES[:4]
    frame = scrape_jobs(
        site_name=selected,
        search_term=search_term,
        location=location,
        results_wanted=min(limit, 100),
        hours_old=720,
        country_indeed="UK",
        proxies=SCRAPE_PROXY or None,
        description_format="plain",
        verbose=0,
    )
    if frame is None or frame.empty:
        return []
    rows = frame.where(frame.notna(), None).to_dict(orient="records")
    return [{str(key): value for key, value in row.items()} for row in rows]
