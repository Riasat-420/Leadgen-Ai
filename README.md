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

LeadGen AI is a local-first lead research and enrichment workspace for discovering, qualifying, deduplicating, and reviewing business leads. It combines a FastAPI backend, a browser dashboard, optional cloud providers, open-source scrapers, and Gemini-powered research enrichment.

The current operating mode is **research-only**. It is designed to collect evidence and prepare reviewed leads for export. SMTP, IMAP, automated email delivery, and message sending are disabled by default.

## What it does

- Discover businesses through local browser scraping and optional Apify actors.
- Crawl business websites and extract structured evidence.
- Use local Firecrawl or Firecrawl Cloud when configured.
- Search public job-board data through JobSpy for hiring and growth signals.
- Enrich leads with Gemini using a fashion-specific research schema.
- Record source URLs, evidence, provider information, and enrichment data.
- Normalize identities and detect likely duplicate businesses.
- Review, qualify, import, and export lead batches.
- Keep provider credentials in the application settings store so they survive browser refreshes and server restarts.

## Current target workflow

The project is configured for UK lead research, including Wales, Scotland, and Greater Glasgow, with a focus on independent apparel and fashion brands. The workflow is provider-agnostic and can be used for other regions or niches by changing the search targets.

```text
Choose region and niche
        ↓
Collect businesses from local scraping and/or Apify
        ↓
Verify websites and collect source evidence
        ↓
Optionally research public job-board signals
        ↓
Enrich and score leads with Gemini
        ↓
Deduplicate and review
        ↓
Export the approved lead batch
```

## Provider layer

The application exposes provider status at `/api/research/providers`.

| Provider | Type | Use | Credentials |
| --- | --- | --- | --- |
| Local scraper | Open source | Browser-based maps/search and website extraction | None for basic use; Chromium required |
| Apify | Cloud | Maps, search, and actors | Apify token in Settings or `APIFY_API_TOKEN` |
| Firecrawl Local | Local service | Website crawling and extraction | No cloud key; local service must be running |
| Firecrawl Cloud | Cloud | Search and website extraction | `FIRECRAWL_API_KEY` |
| JobSpy | Open source | Public job-board research, including LinkedIn Jobs, Indeed, Glassdoor, and other supported boards | None; availability depends on the target site |
| Gemini | AI enrichment | Structured business research and fashion-specific lead enrichment | Gemini API key in Settings or environment |

Providers are optional. Use the dashboard or the provider-status endpoint to confirm which providers are enabled before starting a research job.

### Local Firecrawl

Local Firecrawl is supported through an HTTP service. The default local configuration is:

```env
FIRECRAWL_LOCAL=true
FIRECRAWL_BASE_URL=http://127.0.0.1:3002
FIRECRAWL_API_KEY=
```

Verify it before using the provider:

```powershell
Invoke-RestMethod "http://127.0.0.1:3002/health"
```

The expected response reports `status: ok` and `engine: firecrawl-local`. The LeadGen server and Firecrawl Local are separate processes; both must be running. If installed by the user-level Windows build, start it with:

```powershell
& "$env:LOCALAPPDATA\firecrawl-local\firecrawl-local.exe" serve --port 3002
```

## Requirements

### Required

- Windows 10/11, macOS, or Linux.
- Python 3.13 recommended.
- Git for source installation.
- A modern browser for the dashboard.
- Chromium installed through Playwright for local browser scraping.

### Optional

- Apify account and API token.
- Gemini API key for AI enrichment.
- Firecrawl Cloud API key.
- Firecrawl Local service.
- Docker for container deployment.

No SMTP account is required for the current research-only workflow.

## Installation

### Windows quick install

From the repository directory:

```powershell
Set-Location "C:\Users\<you>\Leadgen-Ai"
.\install.bat
```

The installer creates `.venv313`, installs Python dependencies, installs Playwright Chromium, and creates `.env` from `.env.example` when `.env` does not exist.

### Manual installation

```powershell
Set-Location "C:\path\to\Leadgen-Ai"
py -3.13 -m venv .venv313
& ".\.venv313\Scripts\python.exe" -m pip install -r requirements.txt
& ".\.venv313\Scripts\python.exe" -m playwright install chromium
Copy-Item .env.example .env
```

On macOS/Linux, use a standard Python virtual environment and replace the Windows paths with `.venv/bin/python`.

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

### Gemini

```env
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.8-flash
GEMINI_FALLBACK_MODELS=gemini-3.8-flash,gemini-3.0-flash,gemini-2.5-flash,gemini-1.5-flash
```

Gemini is used for research enrichment, not for sending messages. The application uses the configured model and tries the fallback list when a model is unavailable. A key can also be entered and saved from the dashboard Settings page.

### Apify

Apify can be configured in either place:

```env
APIFY_API_TOKEN=your_apify_token
```

or in the dashboard under Settings → Connections. Dashboard-saved credentials are stored by the application and returned masked after saving. Use the connection test and `/api/research/providers` to confirm availability.

### Firecrawl

For Firecrawl Cloud:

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

### Database

SQLite is the default and is suitable for local research:

```env
DATABASE_URL=sqlite:///./leadgen.db
```

The database is created locally and is intentionally ignored by Git. Existing databases are migrated at startup when new lead research fields are introduced.

## Using the dashboard

1. Open `http://localhost:8005`.
2. Check Settings and save the provider keys you want to use.
3. Confirm provider status.
4. Select the target region, authority, city, and fashion niche.
5. Start a research batch.
6. Review source URLs and evidence for each lead.
7. Run website or decision-maker research where appropriate.
8. Use Gemini enrichment on leads that need additional analysis.
9. Deduplicate and qualify the batch.
10. Export the reviewed records.

The application does not automatically contact leads in the default configuration. Review lead data for accuracy and lawful use before exporting or using it operationally.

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

### Apify connection refused

Clear stale proxy variables, confirm the machine can reach `api.apify.com:443`, and test the saved token from Settings. If the network blocks Apify, use the local provider or JobSpy where appropriate.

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

This repository does not currently declare an open-source license. Treat it as private project code unless the repository owner adds a license. Contributions should include focused changes, tests where practical, and documentation updates for new providers or configuration options.
