# RiskLens AI — Merchant Risk Intelligence System (MRIS)

**Updated codebase for the first three project tasks:** scraper/crawler design, core HTML/text/script extraction, and bounded batch/concurrent processing.

This repository **extends** the original `MRIS_Demo-main` starter. Existing `POST /assess` merchant decisions, rule modules, gateway checks, domain-age code, LLM clients, evaluation utilities and original tests remain in place. A new **`POST /scrape`** endpoint and a responsive browser dashboard provide a standalone scraper playground without requiring an LLM or Streamlit.

## Fastest way to run

On Windows, **extract this repository and double-click `run_dashboard.bat`**. On Linux/macOS, run `bash run_dashboard.sh`. Both launch the local web application at:

**http://127.0.0.1:8000/ui**

API documentation: **http://127.0.0.1:8000/docs**

The first run installs the minimal server packages automatically into a project `.venv` (internet connection needed once). Python 3.11+ is recommended.

> The supplied launchers set `MRIS_LLM_MODE=mock` so that the existing assessment can be demonstrated without a paid model service. **Mock results are illustrative, not real risk decisions.** The scraping feature accesses actual public websites independently of LLM mode.

**[Dashboard preview](docs/dashboard_preview.png)** (visual sample; no live merchant data shown).

## What works now

- Paste a URL list or upload CSV/TXT; one-click scraper or existing risk assessment
- Crawls merchant home, Terms, refund, shipping, contact and checkout pages on the merchant's site (with or without
  `www.`, and help / support subdomains); looks one level deeper and tries a few common paths for policy pages
  the home page does not link
- Extracts visible text, raw HTML previews and inline/external-script metadata
- Optionally fetches up to 3 same-origin JavaScript files per site without executing them
- URL validation, DNS/private network screening, robots.txt, retries, rate limits and capped downloads
- Bounded parallel HTTP requests, per-host limits and batch scheduling
- JSON/CSV downloads, site-status browsing, per-page tabs and responsive dashboard
- CLI, API docs, controlled offline benchmark and regression tests

## One-minute API example

```bash
curl -X POST http://127.0.0.1:8000/scrape \
  -H "Content-Type: application/json" \
  -d '{"urls":["https://example.com"],"include_html":true}'
```

For the **original MRIS assessment** contract:

```bash
curl -X POST http://127.0.0.1:8000/assess \
  -H "Content-Type: application/json" \
  -d '{"urls":["https://example.com"]}'
```

## CLI (from repository root)

```bash
# Linux/macOS
PYTHONPATH=src python -m mris.cli scrape --url https://example.com --include-html -o output/example.json
PYTHONPATH=src python -m mris.cli scrape --file data/urls_sample.csv -o output/sites.csv

# Windows PowerShell
$env:PYTHONPATH="src"
python -m mris.cli scrape --url https://example.com -o output/example.json
```

## Documentation

| Document | Contents |
|---|---|
| [`docs/final_report.md`](docs/final_report.md) | **Final project report** (CRISP-DM): problem, data, method, triage framework, validation plan, results, limitations |
| [`docs/TASKS_1_TO_3_IMPLEMENTATION.md`](docs/TASKS_1_TO_3_IMPLEMENTATION.md) | Crawler, extraction and concurrency: architecture, file responsibilities, endpoints, CLI, security, setup |
| [`docs/llm_detection_layer.md`](docs/llm_detection_layer.md) | The LLM step: prompt, facts and judgements, token pacing and rate limits |
| [`docs/triage_decision_engine.md`](docs/triage_decision_engine.md) | Routing rules, risk flags, confidence threshold, review reasons, tests |
| [`docs/output_integration.md`](docs/output_integration.md) | Output format (JSON / CSV) and how results are passed on |
| [`docs/llm_validation_plan.md`](docs/llm_validation_plan.md) | How the LLM is validated: run-time checks, labelled evaluation, reference levels |
| [`docs/labelling_guide.md`](docs/labelling_guide.md) | How the benchmark sites were hand-labelled |
| [`docs/evaluation_report.md`](docs/evaluation_report.md) | Results on 101 hand-labelled sites: routing, risk flags, MCC / NAICS, confidence, results by industry |
| [`docs/performance_testing.md`](docs/performance_testing.md) | Speed measurements and bottlenecks (section 14 has the current figures) |
| [`docs/ROBOTS_TROUBLESHOOTING.md`](docs/ROBOTS_TROUBLESHOOTING.md) | What to do when sites show as blocked |

**Data and scripts.** The labelled benchmark is `data/List_100SItes_ManualData.csv` (101 sites); saved predictions of
the three evaluations are `data/eval_101_predictions*.csv`. The report figures are recomputed from these files without
crawling or LLM calls:

```bash
python scripts/eval_report.py data/List_100SItes_ManualData.csv data/eval_101_predictions_run3.csv
```

Labelling helpers: `scripts/select_label_sites.py` (choose sites), `scripts/evidence_sheet.py` (evidence columns for
labelling), `scripts/fill_codes.py` (fill MCC / NAICS from the industry number), `scripts/check_terms_contact.py`.

To test the entire project, use `pip install -r requirements.txt` followed by `python -m pytest -q`. The included offline benchmark is `python scripts/benchmark_scraper.py --sites 100 --workers 30`.

## Speed (100 sites in 60 seconds)

Measured on the 101 labelled sites, December 2026 (`docs/performance_testing.md` section 14):

| Part | Result |
|---|---|
| Crawl, cleaning and rules for 100 sites (live sites, 30 at once) | **Met: about 23 s** (was 120-290 s before parsing moved to worker processes) |
| LLM analysis for 100 sites | **Not met on the Groq free tier**: about 2,000 tokens per site, so 100 sites need about 200,000 tokens, which is the free tier's daily allowance (8,000 tokens per minute). A tier with about 200,000 tokens per minute would give an estimated 40 s in total (not measured). |
| 10,000 sites | Not run: about 20 million tokens |

To see the crawl speed yourself (crawl only, no LLM tokens used; `elapsed_seconds` at the top of the output is the
time for the whole batch):

```bash
PYTHONPATH=src python -m mris.cli scrape --file data/List_100SItes_ManualData.csv -o output/crawl.json
```

Do not repeat it many times in a row: some hosts (for example Shopify stores) start answering HTTP 429.

## Important constraints

- The LLM part of the 100-sites/60-seconds target and the 10,000-site run need a paid LLM tier (see Speed above).
  `scripts/benchmark_scraper.py` uses mocked responses and measures the crawler code only.
- Playwright/Chromium rendering is optional and **disabled by default**. See the detailed guide to enable it locally.
- This is a **local development prototype**. Before exposing it publicly, implement authentication, traffic quotas and network-level egress protection against DNS rebinding. Respect robots.txt and website policies.
- Existing `config/config.yaml` configures the risk LLM mode for other team tasks. The launchers deliberately override it with the demonstration/mock LLM.

### Crawling access troubleshooting (November 2026 maintenance update)

If every website displays `BLOCKED` and `0 pages`, see
[docs/ROBOTS_TROUBLESHOOTING.md](docs/ROBOTS_TROUBLESHOOTING.md). The crawler
now reports `robots_unavailable` separately from explicit access restrictions;
it does **not** bypass robots.txt. In PowerShell, run `.\diagnose_access.bat` or the included Python diagnostic:

```powershell
.\.venv\Scripts\python.exe scripts\diagnose_access.py
```

If a trusted corporate/university proxy is required, optional environment
proxy support can be enabled with `$env:MRIS_TRUST_ENV="1"` before launching.
The default remains off. This update preserves the API request format and
original assessment pipeline.
