---
title: LeadGen AI
emoji: "⚡"
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8005
pinned: false
---

# LeadGen AI

LeadGen AI is a local-first lead research workspace for discovering, qualifying, deduplicating, and reviewing business leads. The default workflow uses the bundled Python crawler, Playwright Chromium, and open-source JobSpy. It works without paid API accounts or keys.

The current operating mode is **research-only**. It is designed to collect evidence and prepare reviewed leads for export. SMTP, IMAP, automated email delivery, and message sending are disabled by default.

## What it does

- Discover businesses through local Playwright browser scraping.
- Crawl business websites with the built-in HTTPX and BeautifulSoup crawler; optionally use a separately installed Firecrawl Local service.
- Check public job-board sources through open-source JobSpy where those sites permit access.
- Record source URLs, evidence, provider information, and enrichment data.
- Normalize identities and detect likely duplicate businesses.
- Review, qualify, import, and export lead batches.
- Keep provider credentials in the application settings store so they survive browser refreshes and server restarts.

Every newly scraped record enters a `researching` state first. Qualified mode requires a named decision-maker, their job title, and a public source URL. Leads without all three remain in review and are excluded from qualified results. A missing or blocked public result is recorded as `no_results` or `Unknown`; the system does not invent a person. Access to Google, job boards, and social sites depends on the site and network, so some leads may not qualify.

## Current target workflow

The project is configured for UK lead research, including Wales, Scotland, and Greater Glasgow, with a focus on independent apparel and fashion brands. The workflow is provider-agnostic and can be used for other regions or niches by changing the search targets.

```text
Choose region and niche
        ↓
Collect businesses with local Playwright
        ↓
Verify websites and collect source evidence
        ↓
Optionally research public job-board signals
        ↓
Enrich leads with public evidence; Gemini is optional
        ↓
Deduplicate and review
        ↓
Export the approved lead batch
```

## Provider layer

The application exposes provider status at `/api/research/providers`.

| Provider | Included by default | Use | Requirements |
| --- | --- | --- | --- |
| Playwright + Chromium | Yes | Local Google Maps discovery | Chromium installed by the one-command installer; public network access |
| HTTPX + BeautifulSoup crawler | Yes | Website pages, contacts, social links, and structured people data | Public website access; no API key |
| JobSpy | Yes | Public job-board checks | No API key; target sites may block automated requests |
| Firecrawl Local | Optional | Self-hosted website crawling | `start.bat` starts the local user install when available; core Leadgen works without it |
| Apify, Gemini, Firecrawl Cloud | Optional adapters | External services | Not used in the default workflow; some uses may incur charges |

The default `Auto` Maps option always uses local Playwright and never falls back to a paid actor. Public search uses free public sources only. Paid integrations are opt-in and are not required to install or run Leadgen.

### Local Firecrawl

The built-in HTTPX crawler is the default and does not require Firecrawl. If you have Firecrawl Local installed separately, you can opt into it through an HTTP service:

```env
FIRECRAWL_LOCAL=true
FIRECRAWL_BASE_URL=http://127.0.0.1:3002
FIRECRAWL_API_KEY=
```

Verify it before using the provider:

```powershell
Invoke-RestMethod "http://127.0.0.1:3002/health"
```

The expected response reports `status: ok` and `engine: firecrawl-local`. The LeadGen server and Firecrawl Local are separate processes. On Windows, `start.bat` starts both when Firecrawl Local is installed at the user-level path below. Use `stop.bat` to stop both before restarting with refreshed code. To start Firecrawl Local manually:

```powershell
& "$env:LOCALAPPDATA\firecrawl-local\firecrawl-local.exe" serve --port 3002
```

Google Maps **Auto** mode uses local Playwright for discovery. Website enrichment uses Firecrawl Local only when explicitly enabled; otherwise it uses the built-in Python crawler. Firecrawl Local does not provide Google Maps search.

### Real estate agent research

Batch enrichment and individual decision-maker searches use free public search results for estate agencies. US searches include indexed Realtor.com profile links. UK searches look for agency team pages. A profile alone does not establish a management role. Search indexes can omit profiles or return no results.

For a standalone search, run these commands from the project directory in PowerShell. The output is JSON for review and does not create database records.

```powershell
Set-Location backend
..\.venv313\Scripts\python.exe -m scrapers.estate_agents "Austin TX" --country US
..\.venv313\Scripts\python.exe -m scrapers.estate_agents Glasgow --country UK
```

## Requirements

### Fast UK healthcare batches

Select **NHS directory** in the batch discovery source. Use **Dental practices** or **GP practices**, country **United Kingdom**, and a town or **UK** for a national search. Batches default to 150 and support up to 200 records. Availability varies by area and NHS directory coverage.

The free NHS ODS adapter checks active records with four concurrent detail requests, deduplicates by ODS identity, then uses eight workers to read NHS contact pages and linked practice websites. Website crawling is bounded and serial per domain. It uses existing project dependencies and requires no additional API key. Exports are saved under `data/exports/UK_Healthcare_NHS_batch_<id>.csv`.

Directory rows appear as research records. Qualification requires a named manager or partner supported by website evidence and a practice telephone number. A requested batch size counts practices, not guaranteed qualified contacts. Missing decision-makers remain in review, generic practice contacts are not assigned to individuals, and hiring stays Unknown without verified vacancy evidence. Dental ODS records may omit telephone and website fields.

### Core requirements

- Windows 10/11, macOS, or Linux.
- Python 3.13 on Windows; Python 3.11 or newer on macOS/Linux.
- Internet access for the first install to download Python packages and Chromium.
- A modern browser for the dashboard.
- Chromium installed through Playwright for local browser scraping.

### Optional integrations

- Firecrawl Local service.
- Gemini API key (paid external service; install `requirements-optional-ai.txt` first).
- Apify account and token (paid external service; used only when explicitly selected).
- PostgreSQL server (install `requirements-optional-postgres.txt`); SQLite is included with Python.
- Docker for container deployment.

No SMTP account is required for the current research-only workflow.

## Installation

### Windows quick install

From the repository directory:

```powershell
Set-Location "C:\Users\<you>\Leadgen-Ai"
.\install.bat
```

The installer checks for Python 3.13 and installs it per-user with winget if missing, creates `.venv313`, installs the packages in `requirements.txt`, installs Chromium, and creates `.env` from `.env.example`. No paid account or API key is required.

### Manual installation

```powershell
Set-Location "C:\path\to\Leadgen-Ai"
py -3.13 -m venv .venv313
& ".\.venv313\Scripts\python.exe" -m pip install -r requirements.txt
& ".\.venv313\Scripts\python.exe" -m playwright install chromium
Copy-Item .env.example .env
```

On macOS/Linux, run `sh install.sh` from the repository root. It creates `.venv`, installs the same core requirements, downloads Chromium, and creates `.env`.

## Running the application

### Windows

```powershell
Set-Location "C:\Users\<you>\Leadgen-Ai"
.\start.bat
```

Or run the launcher directly:

```powershell
& ".\.venv313\Scripts\python.exe" run.py
```

Open the dashboard at `http://localhost:8005` and API documentation at `http://localhost:8005/docs`.

The default port is `8005`. Change it with `PORT` in `.env` if required. Stop the server with `Ctrl+C` in the terminal running it.

## Configuration

Copy `.env.example` to `.env` and set only the services you intend to use. Never commit `.env` or paste credentials into an issue or pull request.

### Optional Gemini API

```env
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.8-flash
GEMINI_FALLBACK_MODELS=gemini-3.5-flash-lite
```

Gemini is not required for research or installation. It is a paid external API. To add the optional integration, install `requirements-optional-ai.txt`, then configure the key in Settings or `.env`.

### Optional Apify integration

Apify is not used by `Auto` mode or the public-search fallback. It is a paid external service and is only used when explicitly selected. Configure it only if you choose to use those features:

```env
APIFY_API_TOKEN=your_apify_token
```

or in the dashboard under Settings → Connections. Dashboard-saved credentials are stored by the application and returned masked after saving. Use the connection test and `/api/research/providers` to confirm availability.

### Optional Firecrawl

The built-in local crawler is the default. Firecrawl Cloud is a paid external service and is not used by the default workflow:

```env
FIRECRAWL_LOCAL=false
FIRECRAWL_BASE_URL=https://api.firecrawl.dev
FIRECRAWL_API_KEY=your_firecrawl_key
```

For Firecrawl Local:

```env
FIRECRAWL_LOCAL=true
FIRECRAWL_BASE_URL=http://127.0.0.1:3002
FIRECRAWL_API_KEY=
```

### Network proxy handling

If the machine has stale proxy variables pointing to an unavailable local proxy, the application can bypass them:

```env
LEADGEN_BYPASS_PROXY=true
```

If your organization requires a proxy, set this to `false` and configure the proxy in the operating system or process environment.

To route local scraping requests through an authorized proxy, set `SCRAPE_PROXY` in `.env`, for example `http://user:password@proxy.example:8080`. It applies to Playwright Maps, direct website crawling, JobSpy, and Apify API requests. The local Firecrawl service is a separate process and does not inherit this setting; configure its outbound proxy in that service if needed. Standard `HTTP_PROXY`/`HTTPS_PROXY` variables also remain supported. Keep request pacing enabled: proxies do not remove site rate limits or access restrictions.

### Database

SQLite is the default and is suitable for local research:

```env
DATABASE_URL=sqlite:///./leadgen.db
```

The database is created locally and is intentionally ignored by Git. Existing databases are migrated at startup when new lead research fields are introduced.

## Using the dashboard

1. Open `http://localhost:8005`.
2. Confirm local provider status.
3. Select the target region, authority, city, and niche.
4. Start a research batch.
5. Review source URLs and evidence for each lead.
6. Run website or decision-maker research where appropriate.
7. Add Gemini only if you want optional external AI enrichment.
8. Deduplicate and qualify the batch.
9. Export the reviewed records.

The application does not automatically contact leads in the default configuration. Review lead data for accuracy and lawful use before exporting or using it operationally.

Older records created before the research gate can be processed with:

```powershell
Invoke-RestMethod -Method Post "http://127.0.0.1:8005/api/research/backfill?limit=100"
```

## Research and enrichment data

The lead model stores standard business information plus research fields such as:

- Research status and provider.
- Source URLs and evidence records.
- Website health and crawl results.
- Hiring or job-board signals.
- Fashion-specific enrichment, including product/category signals, independent-brand indicators, geography, brand positioning, ecommerce signals, and recommended next research action.
- Decision-maker research results where publicly available.

The system records evidence so reviewers can distinguish discovered facts from AI-generated interpretation. Gemini output is an assistive summary and should be checked against the cited source material.

## API overview

Interactive documentation is generated by FastAPI at `/docs`.

| Area | Example endpoints | Purpose |
| --- | --- | --- |
| Leads | `GET /api/leads` | List and filter leads |
| Leads | `POST /api/leads/{id}/analyze` | Run AI analysis |
| Leads | `POST /api/leads/{id}/crawl-website` | Crawl a lead website |
| Research | `GET /api/research/providers` | Show provider status |
| Research | `GET /api/research/dedupe` | Inspect duplicate candidates |
| Research | `POST /api/research/leads/{id}/website` | Research a lead website |
| Research | `POST /api/research/backfill` | Enrich older pending leads |
| Job research | `GET /api/research/jobs/search` | Search supported job boards |
| Scraping | `POST /api/scrape/start` | Start a scraping job |
| Scraping | `GET /api/scrape/status/{id}` | Read job progress |
| Scraping | `GET /api/scrape/{id}/export` | Export a scraping job |
| Settings | `GET /api/settings` | Read masked configuration state |
| Settings | `POST /api/settings` | Save application settings |
| Settings | `POST /api/settings/connections/apify` | Save Apify connection |
| Settings | `GET /api/settings/connections/apify/test` | Test Apify connection |
| Verification | `/api/verification/*` | Import, review, batch, and export workflows |

## Project structure

```text
Leadgen-Ai/
├── backend/
│   ├── ai/                 Gemini analysis and enrichment
│   ├── research/           Research normalization and enrichment helpers
│   ├── routers/            FastAPI route modules
│   ├── scrapers/           Local, Apify, Firecrawl, and JobSpy adapters
│   ├── database.py         SQLAlchemy models and database access
│   ├── config.py           Environment and runtime configuration
│   └── main.py             FastAPI application entry point
├── frontend/
│   ├── index.html          Dashboard shell
│   ├── css/                Dashboard styles
│   └── js/                 Dashboard and provider interactions
├── data/                   Local data and export location
├── requirements.txt        Python dependencies
├── .env.example            Safe configuration template
├── install.bat             Windows installation script
├── start.bat               Windows application launcher
├── run.py                  Port-aware development launcher
├── IMPLEMENTATION_PLAN.md  Product and workflow plan
└── STANDALONE.md           Standalone operating notes
```

## Development and verification

Compile the backend:

```powershell
& ".\.venv313\Scripts\python.exe" -m compileall -q backend
```

Run the test suite:

```powershell
& ".\.venv313\Scripts\python.exe" -m unittest discover -s backend -p "test*.py" -q
```

Check the live service:

```powershell
Invoke-RestMethod "http://127.0.0.1:8005/health"
Invoke-RestMethod "http://127.0.0.1:8005/api/research/providers" | ConvertTo-Json -Depth 5
```

## Troubleshooting

### Port 8005 is already in use

Stop the other LeadGen terminal with `Ctrl+C`, or identify the process using the port before restarting. The launcher intentionally refuses to start a second server on the same port.

### Optional Apify connection refused

Apify is optional. A failed connection does not affect local Playwright, the built-in crawler, or JobSpy.

### Gemini model not found

Check the configured model and fallback list. If Google changes model availability, update `GEMINI_MODEL` and `GEMINI_FALLBACK_MODELS`, then restart the server.

### Firecrawl Local is unavailable

Start the local service, verify `/health` on port `3002`, and restart LeadGen after changing `.env`. Firecrawl Local is not started automatically by `start.bat`.

### Keys disappear after a browser refresh

Use the Save action in Settings and confirm the server returns a masked key. Credentials are intentionally never displayed in full. If the server was started before a `.env` change, restart it so environment configuration is reloaded.

### Chromium is missing

```powershell
& ".\.venv313\Scripts\python.exe" -m playwright install chromium
```

## Responsible use

Use public information lawfully, respect applicable terms of service and robots guidance, avoid bypassing access controls, and apply reasonable rate limits. Review provider rules before collecting data from a site. Do not use the system to send unsolicited messages; outreach is disabled by default in research mode.

## License and contribution

See [REQUIREMENTS.md](REQUIREMENTS.md) for core packages, upstream licenses, optional integrations, and one-command installation details. This repository does not currently declare a license for Leadgen's own source code; third-party package licenses do not license this repository. Treat it as private project code unless its owner adds a project license.
