# Leadgen requirements

Leadgen's default workflow is local-first and needs no paid account, API key, proxy subscription, or external database. First installation downloads open-source Python packages and the Playwright Chromium browser.

## One-command installation

Windows PowerShell or Command Prompt:

```bat
install.bat
```

The installer uses Python 3.13. If it is missing, it attempts a per-user install through Windows Package Manager (`winget`). It then creates `.venv313`, installs `requirements.txt`, downloads Chromium, and creates `.env` from `.env.example` without overwriting an existing `.env`.

macOS or Linux:

```sh
sh install.sh
```

The script uses Python 3.11 or newer, creates `.venv`, installs the same core requirements, downloads Chromium, and creates `.env` when needed.

Start the app with `start.bat` on Windows or `.venv/bin/python run.py` on macOS/Linux. The default address is `http://localhost:8005`.

## Core Python packages

Versions are resolved from the ranges in `requirements.txt` during installation. These packages are open-source; the license shown is the upstream project license.

| Package | Purpose | Upstream license |
| --- | --- | --- |
| FastAPI | Local HTTP API | MIT |
| Uvicorn | Local ASGI server | BSD-3-Clause |
| Playwright | Browser automation | Apache-2.0 |
| Chromium | Browser installed by Playwright | BSD-3-Clause and bundled third-party notices |
| BeautifulSoup4 | HTML parsing | MIT |
| HTTPX | HTTP requests and website crawling | BSD-3-Clause |
| python-dotenv | `.env` configuration | BSD-3-Clause |
| SQLAlchemy | SQLite database access | MIT |
| APScheduler | Local task scheduling | MIT |
| python-multipart | Multipart form and file uploads | Apache-2.0 |
| email-validator | Pydantic email field validation | Unlicense |
| lxml | HTML/XML parser | BSD-3-Clause |
| python-jobspy | Public job-board adapter | MIT |

Python includes SQLite; no separate database server is needed by default.

## Optional packages and services

| Optional item | Install/configure | Notes |
| --- | --- | --- |
| Gemini SDK | `pip install -r requirements-optional-ai.txt` | Open-source SDK for a paid external API. Leave `GEMINI_API_KEY` empty for local-only operation. |
| PostgreSQL driver | `pip install -r requirements-optional-postgres.txt` | Only needed when configuring PostgreSQL instead of default SQLite. |
| Firecrawl Local | Install and run the separate self-hosted service | The built-in HTTPX/BeautifulSoup crawler is included and is the default, so Firecrawl is not required. |
| Apify | Configure an account only if explicitly selecting the Apify provider | Paid; never used by `Auto` mode or the free public-search fallback. |

## Runtime requirements and limits

- Chromium and Python dependencies are downloaded during first setup; this is not an offline installer.
- Google Maps, public websites, social pages, and job boards can block or rate-limit automated access. Leadgen records unavailable results as unknown/no-results and does not fabricate names or hiring status.
- The local crawler extracts public website content, contact links, emails, phone links, social links, and structured people data. It cannot reveal private social profiles.
- Qualified mode requires a decision-maker name, job title, and public evidence URL. Leads without those details remain in review and are not counted as qualified; Gemini can summarize evidence but does not invent or verify a person's identity.
- JobSpy is a free open-source adapter, but individual job-board access is controlled by each site and can fail without credentials or proxies.
- No proxy list is bundled. If a user configures an authorized proxy, `SCRAPE_PROXY` applies to local Playwright, direct HTTP crawling, JobSpy, and Apify API requests. It does not change the separate Firecrawl Local service's outbound network.
