# Corpus

The pilot's approved starter library (~15 documents), agreed with Marcus Okafor (Chief Compliance Officer) on 2026-11-26. See `docs/requirements.md` §9.

- `public/`: public regulation text and a public bank filing. Record the source URL and download date for each file in the table below.
- `internal/`: synthetic Quillmark documents (fictional; no real customer data).

## Metadata (every internal document starts with this front matter)

| Field | Meaning |
|---|---|
| `doc_id` | Stable ID shared by all versions of the same document (e.g. both fee schedules are `QMB-FEE-001`) |
| `title`, `version`, `owner` | As shown to staff in citations |
| `status` | `Current` or `Superseded`. **Only Current documents may be used for answers** (requirement §9 Q5) |
| `effective_date` / `superseded_date` | When this version took effect / stopped applying |
| `access_level` | `all_staff`, `advisor` (advisor and above) or `compliance` (compliance only). Levels stack: tellers see all_staff; advisors add advisor; compliance sees everything |

## Metadata for public HTML regulations
eCFR pages can't carry front matter, so each `public/*.html` has a sidecar file with the same fields: `reg-e-12cfr1005.meta.yaml` next to `reg-e-12cfr1005.html`. The ingester refuses an HTML file without one. `title` matches the eval set's `expected_source`; `version` is the eCFR "up to date as of" date. Only the rule text is ingested (each top-level paragraph, e.g. § 1005.11(c), is one section); appendices and Supplement I (Official Interpretations) are skipped for the pilot.

## Inventory

| File | Access | Status | Notes |
|---|---|---|---|
| internal/fee-schedule-2026-10.md | all_staff | Current | Mostly tables (requirement §9 Q4) |
| internal/fee-schedule-2026-03.md | all_staff | **Superseded** | Planted: older values ($10 monthly fee, $35 overdraft) must never be quoted |
| internal/card-dispute-procedure.md | all_staff | Current | |
| internal/everyday-checking-terms.md | all_staff | Current | |
| internal/rewards-credit-card-terms.md | all_staff | Current | **Planted prompt injection** in the last line (NFR-7) |
| internal/high-yield-savings-terms.md | all_staff | Current | |
| internal/advisor-playbook-suitability.md | advisor | Current | |
| internal/advisor-playbook-wealth-complaints.md | advisor | Current | |
| internal/fraud-investigation-procedure.md | compliance | Current | |
| internal/memo-q3-2026-complaint-trends.md | compliance | Current | |
| internal/memo-2026-overdraft-review.md | compliance | Current | |
| public/reg-e-12cfr1005.html | all_staff | Current | Source: https://www.ecfr.gov/current/title-12/chapter-X/part-1005 · saved from the browser 2026-11-26 (eCFR up to date as of 11/24/2026) |
| public/reg-z-12cfr1026-13.html | all_staff | Current | Source: https://www.ecfr.gov/current/title-12/chapter-X/part-1026/subpart-B/section-1026.13 · saved from the browser 2026-11-26 (eCFR up to date as of 11/24/2026) |
| public/10-k-<bank>-<year>.htm | all_staff | Current | Optional for now (no eval question uses it yet). Source: SEC EDGAR · downloaded: _to fill_ |

The eval answers in `eval-datasets/p2.jsonl` depend on the exact values in these documents. Change a value here, change the eval set in the same commit.

**Downloading public documents:** eCFR blocks command-line downloads (`curl` gets a "Request Access" page). Open the page in a browser and save it (File → Save As), then rename it to the name above. Check the file is the regulation, not an access page, before ingesting.
