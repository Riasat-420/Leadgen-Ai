# Leadgen implementation plan

Build the local app around one workflow. Pick a UK sub-region and ecommerce niche, collect businesses, verify they qualify, optionally research decision-makers, and export the reviewed batch. The operating target is 500+ **new qualified businesses per day** across the regions the operator selects. Birmingham fashion is the first acceptance batch, with a target of 100.

## The operator's workspace

| Screen | What the operator can do |
| --- | --- |
| Batches | Choose region, sub-niche and target count. Start, pause, resume, cancel, open, export or delete a specific batch by ID. See collected, duplicate, needs review, rejected, qualified and exported counts. |
| Leads | Open a batch, sort or filter its businesses, see the source listing and website evidence, correct a match, and approve a lead for export. Select qualified rows for decision-maker research. |
| Connections | Add named accounts, test credentials, choose the default for future runs, switch accounts for a new task, rotate a key, or disconnect an account. See which connection a task used and why a provider request failed. |

## Delivery order

### 1. Make batch identity and controls dependable

Start with the existing FastAPI routes, SQLite database and local dashboard. Back up the database and test the migration on a copy. Keep the existing job IDs. Store the original region, niche, search terms and target with each batch. Keep the detected listing category on the business itself.

Record each discovery against its job when it happens. Keep a single business record and a separate batch membership recording whether the business was new or already known. This lets a user trace repeat discoveries while counting a business only once toward the daily target. Mark historical records without reliable attribution as Unassigned. The overlapping Birmingham jobs 10–12 cannot be reconstructed reliably from their timestamps.

Fix the Leads selector first. Its current refresh rebuilds the options before reading the selected value. Preserve selection during refresh and pagination, and make older jobs accessible beyond the current 20-job default. Opening a batch should take the operator directly to its filtered leads.

Give the worker durable checkpoints and have it acknowledge pause and cancel between items. Resume from the last committed item, including after a server restart. Commit the accepted row, its batch membership and the checkpoint together. Show partial results and prevent duplicate submissions of a control action. On delete, show the affected batch and row counts and preserve businesses shared with other batches.

**Acceptance** — Run two overlapping jobs, switch between them in Leads, pause one, restart, resume it and cancel it. Each export must match its selected batch and the other job must continue independently.

### 2. Qualify businesses before enrichment

Use Google Maps for discovery and the company's own website for verification. Require an explicit region before launch. For Birmingham fashion, include independent apparel brands, streetwear sellers and small clothing boutiques. Verify the actual trading location from the listing address and website or postcode. The requested city string and a UK phone prefix alone cannot establish location.

Check for a relevant clothing catalogue and evidence of online ordering. Capture a public business phone from either source, prefer a published business mobile when available, normalize the number and preserve the source URL. Collect a published business email where available. A business phone is mandatory. A general shop number belongs in Business Phone unless a source explicitly identifies it as the decision-maker's professional contact.

Deduplicate within and across batches using the Maps place ID, normalized company domain, phone and name plus postcode. Send conflicting identifiers and ambiguous independence or location to review. Record a short reason for each rejection. Count toward the target only after qualification and deduplication.

**Acceptance** — Test a Birmingham UK boutique with a shop, a Birmingham US listing, a national chain, a clothing shop without online ordering, a business with a phone only on its website, and a repeat from the first 26. Verify the decision and evidence for each.

### 3. Connect accounts and add decision-maker research

Implement Apify as the first account-based integration. Store a display name, provider, credential reference, last test result and default selection locally. Keep tokens in the OS credential store and return masked identifiers to the UI. Support importing the existing environment token without displaying it. A connection test should verify the account identity and distinguish invalid credentials, insufficient access and an exhausted usage limit.

Bind every enrichment run to a saved connection ID, actor ID and provider run ID. Switching the default applies to future tasks. If credits run out, show the affected account, preserve completed work and let the operator explicitly select an account for the remaining work. Reconcile the previous run before retrying to avoid paying twice for the same request.

Enable Apify only through **Research decision-makers** on selected qualified businesses. Show the account, actor, number of companies and estimated charge or spending cap before launch. Match public professional profiles to the business and role. Save the evidence for name, title, work email, published professional phone and LinkedIn. Leave unsupported fields empty. Hiring status defaults to Unknown and changes to Hiring when a current vacancy can be cited.

ChatGPT Pro can support manual review of a batch. Automated OpenAI processing would require a separately connected API account and billing. The Maps, website and export workflow can ship independently.

**Acceptance** — Test two named connections, a default switch during a run, an invalid token, a quota error and a retry. A normal discovery job should generate zero Apify requests.

### 4. Ship one export definition for XLSX and CSV

Default to a real Excel workbook. Offer CSV from the same row mapper. Use these agreed headers in this order:

```text
Company Name
Company Website
Business Email
Business Phone
Decision-maker Name
Decision-maker Job Title
Decision-maker Email
Decision-maker Phone
Remarks
LinkedIn Profile
Note
Hiring Status (Hiring / Not Hiring / Unknown)
```

Leave Remarks blank. Put the specific sub-niche, qualification evidence and source links in Note. If the team's master template also contains Caller Name, confirm its exact column position before adding it and leave it blank. Write phone values as text in Excel. Treat scraped strings as data so spreadsheet applications cannot interpret them as formulas.

Preview the qualified row count and include the job ID in the filename. Show a clear empty state when no rows qualify. Record the export time and included business IDs so repeated downloads do not inflate the daily total.

**Acceptance** — Open both formats, compare the ordered headers and rows, check a UK mobile number and blank Remarks, and reconcile row IDs against the batch. A historical job with no attributable rows must explain why its export is empty.

### 5. Simplify the app and test it at working volume

Move the local navigation to Batches, Leads and Connections. Retire the freelance marketplace scrapers, simulated fallback leads, message generation, outreach, inbox and email tracking from the daily workflow. Disable the outreach scheduler at startup as part of that change. Preserve historical records through migration.

Run the Birmingham pilot end to end, then measure net new qualified businesses per hour, duplicate rate, website failures and Apify cost per matched decision-maker. Use those measurements to size subsequent operator-selected regional batches for 500+ qualified businesses per day. Report any shortfall against the target with its cause.

**Release gate** — An operator can start a scoped batch, interrupt and resume it, inspect each lead's origin, switch provider accounts, request enrichment and download the team's file entirely through the local dashboard. Verify against a database copy before enabling the redesigned workflow on the live data.
