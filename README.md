# BDX Copilot

BDX Copilot turns messy insurance bordereaux into clean, validated data in minutes. Unfamiliar columns are mapped to a standard schema, a rules engine catches every data issue, and each issue comes with a plain-English fix. Everything runs on built-in rules for free; Claude AI can be switched on for mapping and explanations. Built with Next.js, FastAPI, pandas and (optionally) the Claude API.

## Two modes

| | Built-in rules (default, free) | Claude AI (optional) |
|---|---|---|
| Column mapping | Header matching plus content checks (dates, numbers, state codes, ZIPs, CM/OCC, P/X…) | Claude proposes the mapping with a confidence score and reason |
| Validation | Rules engine | Rules engine (always; the AI never decides validity) |
| Issue explanations | Rule-specific text with the diagnosis and an example row | Claude writes the explanation and suggested fix |
| Needs | Nothing | Claude API credentials and credits |

The "Use Claude AI" toggle appears enabled only when the server has Claude credentials. If a Claude call fails (no credits, network), that step falls back to the built-in rules. Set `BDX_AI=off` to hide AI entirely.

## The problem

MGAs send carriers premium and claims bordereaux every month, each with its own column names, date formats and quirks. Analysts spend hours mapping and checking them by hand before the data can be loaded.

## What it does

1. **Upload** a CSV or Excel premium bordereau.
2. **Column mapping.** Each source column is matched to the standard schema with a confidence score and a one-line reason, using both the header and the column's contents. Mappings under 80% confidence need a click to confirm before validation can run.
3. **Validation engine.** Deterministic pandas rules check every row in three passes (see [Critical data elements](#critical-data-elements-cdes) below):
   - **Raw format:** missing values, placeholders posing as values (`N/A`, `TBC`, `-`), unreadable dates, dates in a different format from the rest of the file, files whose dates could be day-first or month-first, non-numbers, shorthand amounts (`1M`, `500K`), currency, USPS state and ZIP codes (including ZIPs that lost their leading zero in Excel), NAICS/SIC code length, and allowed values for every coded field.
   - **Cross-field logic:** expiration before effective date (with day/month-swap diagnosis), policy term, transaction date in the future or after expiration, transaction type vs New / Renewal, attachment vs primary/excess, deductible vs limit, share %, negative amounts and premiums, commission and net-premium arithmetic.
   - **File level:** unmapped required fields, duplicate rows and policies, control totals per currency, and completeness per required field.
4. **Issue summary.** Issues are grouped by rule and field, and each group is explained in plain English with a likely fix, e.g. *"6 rows: expiration date before effective date. The day and month look swapped."*
5. **Export** a cleaned file in the standard schema (with a `row_status` column), the issue list as CSV, and a PDF validation report.

## Critical data elements (CDEs)

All of these are required. A file with a CDE column missing, or with empty or placeholder CDE values, fails validation, and the results page shows completeness per field.

| CDE | Field | Format check |
|---|---|---|
| Limits | `limit` | number ≥ 0 (shorthand like `1M` is read, with a warning) |
| Share % | `share_pct` | above 0 and up to 100; 0–1 flagged as a likely fraction |
| Attachment | `attachment` | number ≥ 0; must be > 0 for excess, warning if > 0 on primary |
| Deductible | `deductible` | number ≥ 0; warning if larger than the limit |
| Industry | `industry` | NAICS (2–6 digits), SIC (4 digits) or a description |
| Risk Basis | `risk_basis` | text; optional allowed list |
| Risk Size | `risk_size` | number ≥ 0 |
| Risk Size Group | `risk_size_group` | text; optional allowed list |
| Claims Basis | `claims_basis` | Claims Made or Occurrence (accepts CM, OCC, Claims-Made…) |
| Primary Excess Indicator | `primary_excess` | Primary or Excess (accepts P, X, XS, Umbrella…) |
| Account Type | `account_type` | text; optional allowed list |
| New / Renewal | `new_renewal` | New or Renewal (accepts N, R, NB, REN…); must agree with transaction type |
| Coverage Type | `coverage_type` | text; optional allowed list |
| Effective Date | `inception_date` | date in the file's format |
| Expiration Date | `expiry_date` | date; after the effective date, term up to 18 months |
| Transaction Date | `transaction_date` | date; not in the future, not after expiration |
| Insured Mail Address | `insured_address` | text |
| Insured State | `insured_state` | USPS code for US risks |
| Insured Postal Code | `insured_postal_code` | 5-digit ZIP or ZIP+4 for US risks |

Also required: policy number, insured name, transaction type, currency and gross premium.

**Transaction types:** `NB` new business, `REN` renewal, `MTA` endorsement / additional or return premium, `CAN` cancellation, `REI` reinstatement, `EXT` extension. Common spellings (New Business, Endorsement, CXL, Reinstatement…) are normalised. Anything else is an error, and negative premium is allowed only on MTA and CAN.

**Your own code lists:** Risk Basis, Risk Size Group, Account Type, Coverage Type and Industry are checked for format only until you fill in their `allowed` list in [`backend/app/schema.py`](backend/app/schema.py). After that, any other value is an error.

**Non-US risks:** state and ZIP rules apply when the country is US or no country column is mapped; other countries only need a value.

## Design decisions

- **The LLM proposes, the rules decide.** Claude does the fuzzy work (mapping columns, explaining issues). Whether a row is valid is decided only by code in [`backend/app/validation.py`](backend/app/validation.py), so results are auditable and repeatable. Diagnoses such as "day/month swapped" are computed by code and passed to the LLM as hints, not invented by it.
- **Structured outputs, not free text.** Both LLM calls use JSON-schema structured outputs. The target field is an enum of schema fields, so the model can't invent a field.
- **Human in the loop.** Low-confidence mappings need a click. Confirmed mappings are saved as a template per MGA, so the next file from that MGA maps instantly without an LLM call for known columns.
- **Graceful degradation.** If the Claude API can't be reached, mapping falls back to fuzzy header matching and the summary to templated text, and the UI says so.
- **Evaluation, not vibes.** 20 deliberately messy synthetic bordereaux with answer keys, scored by `eval/run_eval.py`.

## Evaluation

`scripts/generate_synthetic.py` uses Faker to build US E&S-style files with all CDEs, realistic header aliases, per-MGA value spellings (CM/OCC, P/X, N/R…), mixed date formats, column shuffles, upper-casing, decoy columns (UMR, binder ref, notes…), an occasional missing CDE column, and injected errors at recorded rows. The alias pool is kept separate from the matcher's hints, so the baseline doesn't see the answers.

| Mapper | Mapping accuracy | Accuracy of auto-accepted mappings | Sent to human review |
|---|---|---|---|
| Header-only fuzzy matching (first version) | 69.3% | 94.4% | 51.2% |
| Built-in rules mapper (headers + contents) | 92.9% | 98.7% | 37.5% |
| Claude (`claude-opus-5-6`) | *run `python eval/run_eval.py --engine claude`* | | |

Mapping accuracy counts every source column; a decoy column scores as correct only if it is left unmapped. The rules engine detects 100% of the injected errors. That number checks the rules against errors written by the same author, so treat it as a regression test rather than a benchmark.

## Run it locally

Requires Python 3.10+ and Node 20+.

```bash
# API
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/uvicorn app.main:app --reload --port 8000

# Web (in another terminal)
cd frontend
npm install
npm run dev      # http://localhost:3000
```

Without credentials the app runs fully on the built-in rules. The `ant auth login` step is only needed for Claude mode.

```bash
cd backend
.venv/bin/python -m pytest                                   # unit tests for the rules
.venv/bin/python scripts/generate_synthetic.py --files 20     # writes eval/data/
.venv/bin/python eval/run_eval.py --engine rules              # free
.venv/bin/python eval/run_eval.py --engine claude             # one API call per file
```

Settings live in `backend/.env.example` (model, effort, review threshold, CORS origins) and `frontend/.env.example` (API URL).

## Project layout

```
backend/
  app/schema.py        standard premium bordereau schema
  app/parsing.py       file loading, date-format detection, messy-number parsing
  app/validation.py    deterministic rules, grouping, control totals
  app/rules_mapper.py  built-in column mapper (headers + contents)
  app/explain.py       built-in issue explanations
  app/llm.py           optional Claude mapping + summary (structured outputs)
  app/engine.py        picks rules or Claude, falls back to rules
  app/reports.py       cleaned CSV, issues CSV, PDF report
  app/storage.py       upload sessions + per-MGA templates
  app/main.py          FastAPI routes
  scripts/             synthetic data generator
  eval/                evaluation runner, synthetic files, results
  tests/               pytest
frontend/              Next.js + TypeScript + Tailwind UI
```

## Data rule

Synthetic data only, generated with Faker. Never upload or screenshot client files, even redacted. Uploaded sample values are sent to the Claude API for mapping.

## Roadmap

- Postgres (Neon or Supabase) for upload history and templates, and S3 for raw files. Storage is in memory plus a local JSON file today, behind a small interface in `storage.py`.
- Claims bordereau schema.
- Deploy: Vercel (web), Render or AWS Lambda (API).
