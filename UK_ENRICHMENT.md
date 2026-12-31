# UK shortlist research

Open [Exports](http://localhost:8005/#exports) on the LeadGen computer. Select a niche to inspect its coverage. Downloads cover the whole shortlist. The review file contains companies with both a matching website and at least one named candidate. The full file also shows failed and conflicting checks. Import registration numbers as text so leading zeros are preserved.

## Review the candidates

1. Start with rows that have a registration number match and the same name in both registers. The name overlap is a clue and can miss middle names or confuse namesakes.
2. Check the company status, actual trading activity and decision-making responsibilities on the cited pages. Companies House records legal roles. A person with significant control may be an investor with no buying responsibilities. No operational job title, telephone number or mailbox is inferred.
3. Check website access and commercial reuse rights before using Approved websites. Keep only confirmed companies for the relevant niche. Refresh tracker exclusions and follow the [screening workflow](CALLER_WORKFLOW.md) before a caller release. No research download is a dial list.

## What the fields mean

- **registration_and_name** requires company name evidence and a matching UK company number. Multiple different registration numbers cause a hold.
- **legal_name_and_postcode** requires the legal name and registered postcode on the same page. Verify shared offices and trading names manually.
- **name_only** and **number_only** remain unconfirmed. Domain spellings are search candidates. A missing result can reflect an unrelated trading name, a blocked page, DNS, a site that needs JavaScript or insufficient public evidence.
- **Active directors or LLP members** covers the successfully read Companies House officer pages. A blank with **not_checked** means that officer data was unavailable. Individual page access stopped after 414 lookups. Those covered the first four niches and 14 logistics companies. Compare niches using the control snapshot for consistent coverage.
- **Active individuals with significant control** uses the [public Companies House snapshot](https://download.companieshouse.gov.uk/en_pscdata.html) and the exact registration number. The matcher excludes ceased entries and corporate controllers from the name field. It generally retains given and family names only. A blank can reflect a corporate owner, statement, protected entry or missing record.
- The registration data comes from the [free company product](https://download.companieshouse.gov.uk/en_output.html). The 1,700-company sample covers two alphabetical parts of one snapshot. Results do not estimate the entire UK market.

## Run again

**Refresh matches** rechecks the local shortlist in `outputs/UK_1700_discovery.csv`. Website and officer results are reusable for seven days. A new public control snapshot can require about 3 GB of bandwidth. Only matching business roles are retained. Existing leads, outreach and the online tracker are untouched. The optional authenticated Companies House API uses `COMPANIES_HOUSE_API_KEY` if configured in the local environment. The bulk control check runs without a key. Do not put credentials in CSVs.

For another input with the same columns, use a separate output directory. Run the following from the project root in PowerShell.

```powershell
.venv313\Scripts\python.exe -B backend/enrich_batch.py --input outputs/UK_1700_discovery.csv --out outputs/UK_enrichment
```

Add `--report-only` to rebuild the CSVs and ZIP from completed local checks without network access. The input requires Niche, Company Name and an eight-character Registration Number. Supply the original official snapshot URL in Source to compare registered postcodes. An optional Company Website supplies a candidate to check. Keep personal research data local and apply the retention and objections process used for the campaign.
