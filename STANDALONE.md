# Running LeadGen independently

Project folder: `C:\Users\adrian.stone\Leadgen-Ai`

Run `start.bat` from any folder and open http://localhost:8005. The launcher starts Firecrawl Local when it is installed at the user-level path. Run `stop.bat` to stop both services and clear the running server before restarting with updated files. Keep the server window open. Codex, MCP and the dashboard tab do not need to stay open for jobs to run.

The launcher refuses to start if the configured port is already occupied. A running old server does not pick up saved code changes. After restarting, `/api/health` must include `runtime_version: local-first-2026-12-23`. The diagnostic saves its complete output to `C:\Users\adrian.stone\Leadgen-Ai\outputs\scraper-diagnostic.txt`.

If the project environment or browser is missing, run `install.bat`. It installs dependencies and Chromium into the same Python 3.13 environment used by the launcher.

Run `.venv313\Scripts\python.exe doctor.py` from the project folder in a normal Windows terminal to check network and Playwright access. Windows application-control permissions and proxy/firewall settings must allow Python, Playwright's Node executable and Chromium. The app does not disable security controls. A failed test in a restricted agent session is not a successful live Google test.

## Scraping and website extraction

Choose Auto or Local in Scraper to use installed Chromium, without paid API keys. Auto always uses local Playwright; it never falls back to Apify. Apify and Gemini are optional external integrations and are not needed for the local workflow.

Local Playwright saves Google Maps listings, then the built-in crawler visits same-site contact/about/team/careers pages and extracts published emails, telephone links, social links, page titles/descriptions, contact forms and explicitly structured people/job titles. Page text and source URLs are saved for review. Personal contacts are never guessed. JavaScript-only or protected pages may remain incomplete.

Open a lead and click **Crawl website** to enrich an older record or retry a website. Crawl status and full extracted evidence appear in the lead details. Website failures do not discard successful Maps listings. Branches are not merged merely because they share an email. UK phones retain their domestic leading zero.

## Job recovery

Use one server process per database, without development reload or multiple Uvicorn workers. New local job parameters are saved. After restart, interrupted local jobs restart with duplicate detection. Paused local jobs remain paused. Older jobs without saved parameters require a fresh search. Previously failed jobs are not automatically relaunched.

The existing outreach scheduler is unchanged. Scraping and crawling do not send messages.

## Verification

From the backend directory:

```powershell
..\.venv313\Scripts\python.exe -m unittest test_standalone test_apify_maps -v
```

Automated checks use controlled HTTP/browser fixtures and an isolated database. Live Google and external website availability must additionally pass the standalone diagnostic. Google challenges, network restrictions, and unpublished details are reported honestly; no zero-failure guarantee is possible.
