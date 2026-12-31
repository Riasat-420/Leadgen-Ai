# LeadGen AI v8 · UK caller research

**Pilot status as of 31 December 2026**
The local workflow is ready for a controlled trial. No prospective list has been released. Existing dashboard totals describe saved research. Count new business only when a unique row is released for the first time. A published number and a screening result do not prove a call will connect.

## UK company discovery across 17 niches

[Combined CSV](outputs/UK_1700_discovery.csv) · [One CSV per niche](outputs/UK_17_niches.zip)

The first shortlist contains 100 distinct companies per niche from parts 4 and 6 of the [Companies House free data product](https://download.companieshouse.gov.uk/en_output.html) dated 31 December 2026. [Product FAQ](https://resources.companieshouse.gov.uk/infoAndGuide/faq/publicDataProduct.shtml) · [SIC definitions](https://resources.companieshouse.gov.uk/sic/) · [Reuse and controller responsibilities](https://www.gov.uk/government/organisations/companies-house/about/personal-information-charter).

These are company-level discovery records. Active register status and [industry codes](https://resources.companieshouse.gov.uk/sic/) are self-reported indicators. This sample excludes dormant accounts and companies with no accounts filed. It covers only part of the alphabet and excludes unincorporated traders. The disabled Australia profile needs separate local sources and rules.

| UK niche | SIC shortlist | Additional company name filter |
| --- | --- | --- |
| Real Estate | 68310 | No |
| Ecommerce | 47910 | No |
| Roofing | 43910 | No |
| Healthcare | 86210 86220 86230 87100 87300 | No |
| Logistics | 49410 53202 52241 52103 | No |
| Digital Marketing Agencies | 73110 | Yes |
| IT & Software | 62012 62020 62030 62090 58290 | No |
| Interior Design | 74100 | Yes |
| Recruitment Agencies | 78109 78200 | No |
| Sales and Marketing | 73110 82200 70229 | Yes |
| Finance | 69201 69202 66220 66190 | No |
| Plumbing | 43220 | Yes |
| Electrical | 43210 | No |
| Construction | 41201 41202 | No |
| HVAC | 43220 | Yes |
| Landscaping | 81300 | No |
| Cleaning | 81210 81221 81222 81229 | No |

Registration numbers and normalised names were deduplicated across the pack. Saved names and available local exclusions were checked. Refresh the full tracker before using the list. Import registration numbers as text to retain zeros. The Register URL is a verification link. Leave it out of the website field. Match the official domain to the company number, confirm actual services and document permission before moving a row into the input template. Keep unsupported rows on hold. Restrict healthcare to business contacts and exclude patient, referral and emergency lines. Check regulated finance activities against the appropriate register.

To refresh from the repository root, run `.venv313/Scripts/python.exe -B backend/source_shortlist.py --part 4 --count 100` against the latest monthly publication. Change the part number to sample another file. Each run writes a separate timestamped discovery folder. Compare by registration number with all previous shortlists before combining runs. A refreshed snapshot can repeat prior companies. No website research or outreach runs during this command.

## V8.1 incremental discovery (31 December 2026)

Real Estate hybrid discovery now rejects exact known profile URLs before fetching, remembers successful noncandidate profile scans for 24 hours, and limits each source to 60 previously unexamined profile reads per run. It retains source-level counts, parse/retrieval failure types and off-target search metrics. Newly matched contacts can begin bounded, provisional enrichment immediately; they are not saved until the complete scanned cohort has passed the shared-route uniqueness check and the existing contact qualification gate. This preserves the existing V8 caller permission, evidence, screening and release rules.

The local Exports > UK company research coverage selector now offers **Fresh website candidates for selected niche**, a two-column CSV of current identity-confirmed official websites excluding known local names/domains. This is a review input, not a qualified list or permission grant. Confirm actual niche and commercial research permission for each site before uploading to Approved websites, and import a fresh complete tracker snapshot. A shortage of fresh site inputs or valid public direct contacts cannot be solved solely with faster execution.

## Run the first pilot

1. Obtain permission for commercial automated research and evidence retention. Keep the scope, permitted domains, date, licence or written approval and expiry with your source register. The app records your confirmation and checks site access. It cannot grant or verify a licence. British Made Clothing and the held eXp sources remain disabled.
2. Make a separate [UTF-8 CSV](frontend/caller-input.csv) for each market. Include only `Company Name` and `Company Website`. Use the published trading name and an official HTTPS website without query parameters or fragments. Use 1 to 2,500 rows and at most 2 MB per file. Start with 100 approved companies per niche and aim for 25 clean releases in each.
3. Open [Discover Leads](http://localhost:8005/#scraper). Import a complete tracker export including past deliveries as exclusions. Choose UK and one of the 17 enabled UK niches, set the location to UK, clear any keywords and select **Approved websites**. Choose a target of 1 to 200 per job. Upload the company CSV and confirm permission only if it applies to every row. Run one job at a time.
4. Open [Exports](http://localhost:8005/#exports) and choose the completed job under **Screened caller list**. Check the stop reason, duplicates, retrieval failures and evidence exclusions. The target counts candidates ready for screening. A completed batch can fall short. The worker checks up to six pages per company and stops early on sustained access failure or zero yield after about 100 checks.
5. Download **Review evidence** and **Screening CSV** when candidates are available. Check each source, current trading activity, UK location, niche, named person, authority, number attribution, purpose and lawful basis. Hold unresolved matches, objections, limitations and ambiguous shared lines. Reviewers must have a basis for using and retaining personal data. Research downloads and the review workbook are unscreened.
6. Screen each number against TPS, CTPS and your internal suppression list through authorised channels. The app validates the CSV you supply. It has no live connection to the registers. Keep `Reference` and `Phone` unchanged as text, including leading zeros. Preserve the original headers. Enter `clear` in each of `TPS`, `CTPS` and `Internal` only when the respective check passed. Enter `yes` in `Reviewed` only after review. Set `CheckedAt` to the actual check time in ISO 8601 with a timezone, within the preceding 24 hours. Leave unverified fields blank. Every number on a record must pass.
7. Within one hour before release, import a fresh, complete tracker snapshot in Discover Leads. Return to Exports and select the batch again. Upload the completed screening CSV and confirm the checks. **Release caller XLSX** records the cleared subset as delivered. Finish screening before first release. Subsequent downloads require the same set to remain eligible, with current checks. The app does not update the online tracker. Record actual deliveries there using the normal process.

## Read the results

| Tier | Minimum evidence in the approved website workflow |
| --- | --- |
| Full | Distinct office and direct work numbers, business email and named work email |
| Contact | Direct work phone and named work email |
| Direct phone | Direct work phone attributable to the named person |
| Agency phone | Suitable office line for a named decision-maker after a completed search for direct contact details |

Each tier requires evidence of company identity, UK location, niche, person and role. Evidence expires after 30 days under this local policy. The one-hour tracker and 24-hour screening windows are operational safeguards. Recheck any change or objection before use. The [ICO guidance on business marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/) explains the wider obligations.

- **Low retrieval** — review access, source quality and site compatibility. Do not bypass restrictions.
- **Fit failures** — inspect whether the website actually shows UK retail or agency activity. Check a product page for retail purchase controls. Missing evidence can mean incomplete capture.
- **Role or phone failures** — inspect the official team and contact pages. A generic office number must stay classified as an office line. Leave unproven details blank.
- **Duplicates** — the approved company workflow conservatively suppresses shared companies and domains, which can exclude distinct branches. Review these separately. Exact matches depend on the supplied tracker and historical coverage. Check possible aliases manually.
- **Zero yield** — review the captured evidence and source mix before trying another approved cohort. Repeated uploads of known companies will be suppressed.

## Validation and scale decision

| Saved dashboard measure | Before | After |
| --- | ---: | ---: |
| All local records | 8,504 | 8,504 |
| Qualified, including agency | 2,246 | 2,078 |
| Fully enriched | 516 | 513 |
| Qualified or fully enriched with both phone fields blank | 158 | 0 |

These are changes in classification. No historical leads were deleted. The 2,591 positive dashboard rows have not been cleared for calling. The offline tests passed 123 cases. The [export probes](outputs/architecture_review_20261231/after_exports.json) retained the valid control and excluded the five invalid cases.

The [saved-text replay](outputs/architecture_review_20261231/replay.json) processed 129 ecommerce cases in job 15. Only 15 showed retail evidence, 11 passed all three fit flags and those 11 failed the person or role test. Zero passed the full set of research checks. Of 18 cases that previously had business phone, name and role evidence keys, only two passed all three fit flags. No original HTML was available to test the new live product-page extraction. The [replay script](outputs/architecture_review_20261231/replay.py) reads the local database in read-only mode, simulates extraction and prints aggregates. It cannot create eligible records.

**Go or stop**
Audit the first 25 new releases per niche in full. Expand towards 100 per niche only with at least 95% audited accuracy for each of identity, role, niche and phone attribution, complete required evidence, zero known duplicates and zero restricted routes. Stop on any prohibited line or invented contact. Keep a separate fixed 100-row historical cohort to measure newly evidenced fields and regressions. Never count those as acquisition.

For five representative eight-hour shifts, measure raw input, unique companies, retrieval failures, fit, named roles, suitable phones, screened releases, reviewer minutes and cost by niche. Count repeat downloads once. A target of 400–500 new releases per shift needs **50–62.5 unique releases per hour**, including screening. At 5% end-to-end conversion that needs 8,000–10,000 genuinely new authorised inputs per shift. This is a planning example. No sustainable yield has been established. Secure replenishing source rights and measure the real conversion before buying more compute or automating a daily schedule.
