# NSOL strict qualification upgrade

1. Restart the existing LeadGen server after active jobs finish.
2. Select Auto (local first) and Complete qualified leads.
3. Optionally upload a current NSOL tracker XLSX/CSV export under Master tracker duplicate exclusions. Imports store additive hashed company names, domains and business phones; no lead rows or online sheets are edited.
4. Choose niche, UK region/city and target. Discovery is bounded to four times target (max 800). Only verified leads count. Incomplete and legacy rows remain available in Review and the research-only spreadsheet view.
5. Export XLSX with NSOL's 13 lead columns, text-formatted UK numbers, blank Caller/Remarks, and separate per-field source evidence. CSV compatibility remains.

Qualification requires verified company identity, niche, location, distinct business and named decision-maker emails and work phones, named leadership role, and field-level evidence. Never guess contact fields. Company social links may be used as a company contact route; unmatched personal profiles are not assigned. Local Firecrawl is preferred when usable, otherwise the safe built-in crawler is used. Paid OpenAI, Gemini and cloud Firecrawl are not automatic fallbacks; Apify requires explicit approval.

Run from backend using the project Python: python -B -m unittest test_qualification_v2 test_standalone test_apify_maps. Offline tests validate rules and mocked flow, not guaranteed live yield. Public work details may be absent; strict targets can require many more candidates.
