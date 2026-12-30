# LeadGen v5: niche-aware contact-first research

Incremental upgrade of the existing local app; no schema migration, no database
copy, no paid API use by default.

## Features included
- File-backed backend/research/niche_profiles.json: all current 11 UK tracker
  categories, reserved Australia tab disabled, and trade profiles. Unknown
  niches keep their own label and strict dual contact policy. Operator can
  edit profiles and source entries; the configuration is re-read when changed.
- Strict v5 qualification: company identity, niche, UK/target location and
  source-backed contact evidence. Ecommerce may use one explicitly named
  attributed work phone (still requires business and named work emails).
  All other profiles require two distinct verified numbers. UK phones must
  contain 11 domestic digits. A shared office line cannot be named direct.
- Contact-first source adapter: optional contact_first discovery mode.
  Directory pages must be publicly accessible, respect robots, same-host/path
  restrictions and bounded retrieval, and link to one corroborating official
  business website. Search snippets never count as evidence. Directory cards can
  fill gaps/identify complete alternate decision-makers; the normal pipeline
  independently verifies all resulting leads before qualification.
- Source catalog contains enabled public detail paths for selected estate,
  healthcare, roofing, recruitment and agency directories; additional
  directories listed but disabled pending detail/permission verification.
  Unsupported niches use Auto/local official-site and registry research.
  No paywall or restricted access bypass. Sources may yield no usable entries.
- Contact-first jobs persist discovery checkpoint and individual lead results;
  three workers, pause/resume/cancel at lead boundaries. V5 checks requeue
  previously checked v2 records once; explicit selected-ID runs can recheck any.
  Existing caller status preserved.
- In-process bounded cache, per-domain request start limit, no disk or remote
  cache of raw contacts. Optional local-only Ollama extractor configuration:
  LEADGEN_OLLAMA_ENABLED=true and LEADGEN_OLLAMA_MODEL=qwen3:4b only after the
  model is installed/verified. Default disabled. It verifies literal source
  quotes, known person, explicit named work route; no cloud credentials and
  no invented values. No model installation is included.
- Local authorized tracker XLSX/CSV import only; hash company, domain, email,
  phone and named contact routes, no raw sheet rows stored. Skip nonlead and
  disabled Australia tabs; metadata shows actual snapshot import time and row
  count. Historical keys retained. Dynamic profile list includes newly
  imported niche tabs. No live synchronization without fresh authorized export.
- Scraper UI category suggestions with editable free text, current phone
  policy and available directory count, explicit Contact-first provider,
  snapshot timestamp, per-niche saved/checked/qualified coverage and cache hits.
  API endpoints GET /api/research/niches and /api/research/niches/metrics.
- Direct person-labelled mailto/tel/aria-label buttons on individual team/agent
  URLs now supported, while rejecting shared office routes.

## Verify
From backend use the existing venv Python:
python -B -m unittest test_qualification_v5 test_qualification_v4 test_qualification_v2 test_existing_qualification test_maps_discovery_v2 test_standalone -q
Expected 47 passing tests. V5 health runtime:
niche-aware-contact-research-v5-2026-12-30.
47 tests passed in copied Linux checkout with temporary dependencies; JS syntax
check passed. Cloud live DuckDuckGo returned no results and direct directory
DNS was unavailable. Windows live test needed: explicit small existing-lead
run with confirmed public source evidence, false positive and missing fields;
measure real qualified count, added fields, time, source success and no paid
usage. Do not imply 400–500/day without benchmark evidence. A 100-row live
benchmark and VPS deployment remain separate next steps.

## Deployment
Patch archive contains only changed/new files and this document. Verify every
old file SHA256 against PATCH_MANIFEST.json before copying; stop on a mismatch.
Back up all existing changed files and SQLite DB separately, without touching
other user changes/configuration. No schema migration. Run tests using Windows
project venv. If tests fail, retain current live service; roll back backed-up
code files only. Restart LeadGen when no job is active; keep Firecrawl running;
check health. Import authorized tracker snapshot using POST
/api/research/tracker-exclusions multipart file only after health and tests.
Never start billed services, VPS purchase, or outreach automatically.
