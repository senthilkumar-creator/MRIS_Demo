# LLM-Based Detection Layer

## 1. Purpose

The LLM layer answers four questions about each merchant website that simple rules cannot settle:

| Task | Output field |
|---|---|
| Industry classification (MCC / NAICS) | `industry_classification` |
| Product / industry match | `product_industry_match` |
| Refund policy ambiguity | `risk_flags.ambiguous_refund_policy` |
| Delayed delivery timeline risk | `risk_flags.delayed_delivery` |

| Restricted / prohibited goods (hybrid: rules + LLM) | `risk_flags.restricted_goods` |

Sections 5 and 6 cover confidence scoring and speed / cost.

## 2. Design principle: the model extracts facts, the code decides

Asking a model only "is this risky?" gives a verdict that cannot be checked and a self-reported confidence
that is almost always 0.9. The layer therefore asks for three things per question:

1. **A verdict** (for example `refund_ambiguous`), kept for compatibility with the existing prompt and tests.
2. **Facts** behind it (for example the return window in days, or the longest delivery time).
3. **A short quote** copied from the page as evidence.

The code (`src/mris/llm/judgements.py`) then:

- **checks the evidence**: a quote that does not appear in the text the model was given is discarded and the
  confidence is capped;
- **decides from the facts** with fixed rules and thresholds from `config/config.yaml`;
- **compares** that decision with the model's verdict. If they disagree, the facts win but the confidence is
  capped, which sends the site to human review.

Every adjustment is recorded and shown in `llm_validation_notes` ("Checks on the LLM answer: ...").

All tasks still use **one LLM call per site**, because of hosted-model rate limits and the
100-sites-in-60-seconds target. The answer is longer, so `llm.max_output_tokens` is 600.

## 3. Pipeline

```
scraper -> clean.py (relevant passages) -> rules (policy present?) -> ONE LLM call -> parse_llm_json
        -> judgements.apply_checks (evidence, facts -> decisions, consistency, restricted keyword matches)
        -> confidence.score_confidence (evidence / coverage factors, calibration) -> decision engine -> SiteResult
```

Questions the rules already settle are not asked: no refund text on the site means "missing refund policy"
(rule), and no delivery text means delivery is not asked.

## 4. The tasks

### 4.1 Industry classification (MCC / NAICS)

| Model returns | Code does |
|---|---|
| `industry_id` (number from `config/industries.yaml`) | Looks up MCC, NAICS and description; the model never writes codes |
| `industry_alt_id` (second industry for mixed catalogs, or null) | Reported in `product_industry_match.details` |
| `industry_conf` | Used as the confidence score |
| `industry_evidence` (2-4 product words from the page) | If fewer than half are on the page, confidence is capped |

Prompt rule: choose the industry covering **most of the catalog**; the second one goes in `industry_alt_id`.
This stopped a shoe retailer that also sells clothing from switching between the two categories.

Industry table corrections: stationery MCC 5111 (wholesale) -> 5943 (stores); hardware NAICS 444130 (2017)
-> 444140 (2022); "Computers and software (retail)" is now `physical: true` (it ships hardware), so a
computer store with no delivery information at all is flagged.
The other codes still need verification against the official MCC and NAICS 2022 lists.

### 4.2 Product / industry match

| Case | Question asked |
|---|---|
| Merchant declared an MCC (`declared_mcc`) | Do the products match the **declared** industry? |
| No declaration | Do the products match the industry the model chose? |

The model also lists up to 3 `off_category_products` (products outside that industry), which appear in
`details` and in the review reason. A mismatch with a declared industry gives the reason
"Product catalog does not match the declared industry '...' (MCC ...; detected: ...)".

Supplying the declared MCC:

- API: `POST /assess` with `{"urls": [...], "declared_mcc": {"<url>": "5661"}}` (optional).
- CLI / evaluation: an optional `declared_mcc` column in the CSV.

If the declared MCC is not in the industry table, the site is compared with the detected industry and the
details say so.

### 4.3 Refund policy ambiguity

| Fact | Meaning |
|---|---|
| `refund_window_days` | Days customers have to return (null = not stated) |
| `refund_process_stated` | The text explains how to request a return or refund |
| `refund_discretionary` | "At our discretion" without clear criteria |
| `refund_final_sale` | Clearly stated: all sales final / nothing refundable |
| `refund_contradiction` | Two refund statements contradict each other |

Decision rules (in order): discretionary or contradiction -> **ambiguous**; clear final sale -> **not
ambiguous**; window and process both stated -> **not ambiguous**; window or process missing -> **ambiguous**;
otherwise the model's verdict is used.

Cross-check: if the page itself states a return window ("returns accepted within 30 days",
"30-day return policy") but the model reports none and calls the policy ambiguous, the confidence is capped.

### 4.4 Delayed delivery timeline risk

| Fact | Meaning |
|---|---|
| `delivery_days_max` | Longest standard delivery time stated, in days ("4-5 business days" = 5, "2-3 weeks" = 21, same-day / next-day = 1) |
| `preorder`, `preorder_dates_given` | Pre-order or backorder items, and whether they have ship dates |

Decision rules: pre-orders without dates -> **risk**; `delivery_days_max` above `decision.max_delivery_days`
(default 14) -> **risk**; otherwise **no risk**. If no time is stated, a "no risk" verdict from the model is used,
but a "risk" verdict becomes **unknown**: the site goes to human review as an inconclusive delivery judgement, and no
delivery flag is raised. In the 101-site evaluation such verdicts were wrong 15 times out of 18. Their evidence was
often not a delivery time at all (delivery weekdays, free-shipping offers). Set `decision.delivery_risk_needs_facts:
false` to use the model's verdict again. When the
site has no delivery text at all, the question is not asked; the existing rule then flags "no delivery
information" for industries marked `physical` in the table.

### 4.5 Restricted / prohibited goods (hybrid)

The check has a rule half and an LLM half, because the text sent to the model is only an extract (about
3,000 characters) and restricted products are often deeper in the catalog.

1. **Rules** (`src/mris/rules/restricted.py`, categories in `config/restricted_goods.yaml`): every crawled page
   is searched for category keywords (whole words, optional plural). Each category gets a match count and up to
   3 short snippets (8 in total).
2. **LLM**: the snippets are added to the prompt as "Keyword matches elsewhere on the site" with the instruction
   that a mention, a ban or a warning is not a sale. The model returns `restricted_goods`, `restricted_conf`,
   `restricted_categories` (ids from the config) and `restricted_evidence`. The prompt defines
   `restricted_conf` as the model's certainty about its answer, not the chance that restricted goods are sold.
   Without that sentence the 101-site evaluation got about 0.1 for most correct "no restricted goods" answers,
   which sent them to review as low confidence (`docs/evaluation_report.md` section 8).
3. **Code** (`llm/judgements.py`):
   - confirmed categories give the reason `prohibited: ...` or `restricted: ...` (policy from the config) with
     the quote;
   - a category with at least `decision.restricted_min_hits` (3) keyword matches that the model does not
     confirm caps the confidence, so a person checks it;
   - listing categories while answering "not sold" caps the confidence;
   - high-risk industries in `industries.yaml` and the keyword fallback when the LLM fails work as before.

| Category id | Policy | Examples |
|---|---|---|
| weapons | restricted | firearm, ammunition, silencer |
| drugs | prohibited | cocaine, MDMA, drug paraphernalia |
| prescription | restricted | prescription medication, without a prescription |
| cannabis | restricted | cannabis, CBD, THC |
| tobacco | restricted | vape, e-liquid, cigarette |
| alcohol | restricted | liquor, vodka, whisky |
| counterfeit | prohibited | counterfeit, replica watch |
| adult | restricted | sex toy, adult toy |
| gambling | restricted | online casino, sportsbook |
| crypto | restricted | cryptocurrency, crypto exchange |

Keywords are deliberately specific ("gun", "wine" and "slots" would match glue guns, wine-red clothes and time
slots). Acquirer and card-network policies differ: review the list with the sponsor.

## 5. Confidence scoring (`src/mris/llm/confidence.py`)

The model's own confidence is almost always 0.9-1.0, so on its own it cannot separate good answers from bad
ones. Each field's score starts from it and is lowered by signals the code can check:

| Signal | Effect | Where |
|---|---|---|
| Evidence quote not on the page | capped at 0.5 | judgements.py |
| Verdict disagrees with the extracted facts | capped at 0.5 | judgements.py |
| Rules disagree (return window, restricted keywords) | capped at 0.5 | judgements.py |
| Confidence key left out by the model | 0 | analyze.py |
| No quote / product words given (not needed for "no restricted goods") | x 0.85 | confidence.py |
| Refund or delivery judged without a refund / shipping page | x 0.85 | confidence.py |
| Calibration map, if `config/calibration.yaml` exists | raw score -> observed accuracy | confidence.py |

Every adjustment is listed in `llm_validation_notes`. The decision engine still sends any field below
`decision.confidence_threshold` (0.70) to human review.

**Calibration.** With labelled data, `python -m mris.eval.run_eval labels.csv --write-calibration
config/calibration.yaml` reports, per field, the Brier score and the accuracy in each confidence band
(0-0.5, 0.5-0.7, 0.7-0.8, 0.8-0.9, 0.9-1.0), and writes calibration points from bands with at least 10 sites.
Check the calibrated scores on a different labelled set than the one used to fit them. This project has one labelled
set, so no calibration file is used (`llm_validation_plan.md` section 7.4). Without one, scores rank answers by how
much they can be trusted but are not probabilities.

## 6. Speed and cost

Measured on four sites (6pm.com, adafruit.com, ae.com, 1800flowers.com), one call each:

| Model | Seconds per call | Prompt tokens | Output tokens (of which reasoning) |
|---|---|---|---|
| openai/gpt-oss-20b (configured) | 0.6-0.8 | 1,350-2,050 | 320-460 (150-270) |
| openai/gpt-oss-120b | 0.7-1.6 | same | 200-440 (90-250) |
| qwen/qwen3.8-27b | 0.6-1.0 | same | 180-280 (not reported) |

The models gave different answers on some sites; which is more accurate can only be decided with labelled data
(`scripts/llm_benchmark.py --labels`).

**The real limit is the provider's token budget, not call time.** The Groq key used for testing allows
8,000 tokens per minute, 1,000 requests per day (`x-ratelimit-*` response headers) and 200,000 tokens per day
(reported only in the HTTP 429 message). At about 2,000 tokens per site that is roughly 4 sites per minute and
only about **100 sites per day**: the daily token limit is the binding one (two full 101-site evaluations in one day
exceeded it). The 100-sites-per-minute and 10,000-site targets need a paid tier or a different provider. Calls are
counted by tokens actually used, not by `max_tokens`.

What the code does:

- **Pacing** (`llm/client.py`, `TokenPacer`): reads `x-ratelimit-remaining-tokens` / `x-ratelimit-reset-tokens`
  from each response and waits before a call that would exceed the budget, instead of failing with HTTP 429
  (`llm.rate_limit_pacing`, `expected_output_tokens`, `max_pacing_wait_seconds`). Until the first response has
  reported the budget, only one call is in flight (otherwise the first burst of parallel calls alone exceeds a
  free-tier limit), and tokens reserved by calls still in flight are subtracted from the budget a response
  reports. HTTP 429 answers are retried after `retry-after` (up to 60 s, at most 4 times) without using up the
  normal attempts. Measured on the Groq free tier: 15 sites with 6 parallel calls, no 429 failures (before the
  fix, 24 of 101 sites failed).
- **Daily limit** (`llm/client.py`): a 429 whose message names a per-day quota ("tokens per day (TPD)" or
  "requests per day (RPD)") is not retried. The client remembers it until `retry-after` has passed, so the
  remaining sites of the batch fail at once with the reason "daily limit of the LLM provider reached; try again in
  about N min" instead of each calling the server and failing in turn. The sites go to human review as usual.
- **Answer cache** (`llm/cache.py`): answers are stored under a hash of model + messages, so an unchanged site
  is not sent again (`llm.cache_enabled` or `MRIS_LLM_CACHE=1`, `cache_ttl_days`). Off by default, because
  stability runs must call the model every time.
- **Shorter prompt wording** for every question except the refund definition, whose wording is tested.
- **Cache-friendly order**: fixed instructions and the industry list first, page-specific keyword snippets and
  website text last, so the provider can reuse the start of the prompt (Groq reported about 1,280 of 2,000
  prompt tokens as cached).
- **Model choice**: `scripts/llm_benchmark.py` sends identical prompts to several models and reports time,
  tokens, failures, run-to-run agreement and (with labels) accuracy. Switching model is one line in
  `config/config.yaml`.
- **Not done: several sites per call.** It would save repeated instructions, but one bad answer would fail
  several sites, answers can be attributed to the wrong site, and longer answers get cut off; the provider's
  prompt cache already covers most of the repeated text.

## 7. Configuration (`config/config.yaml`)

| Setting | Default | Meaning |
|---|---|---|
| `decision.max_delivery_days` | 14 | Stated delivery time above this = delivery risk |
| `decision.evidence_check` | true | Turn the evidence / fact checks on or off |
| `decision.unverified_confidence_cap` | 0.5 | Confidence when evidence is missing from the page or verdict and facts disagree |
| `llm.max_output_tokens` | 600 | Room for facts and quotes (doubled automatically if an answer is cut off) |
| `decision.restricted_min_hits` | 3 | Unconfirmed keyword matches that send the site to review |
| `confidence.no_evidence_factor` | 0.85 | Factor when an answer gives no quote |
| `confidence.no_dedicated_page_factor` | 0.85 | Factor when refund / delivery is judged without its page |
| `confidence.calibration_file` | config/calibration.yaml | Optional calibration map |
| `llm.rate_limit_pacing` | true | Wait for the token budget instead of failing with HTTP 429 |
| `llm.cache_enabled` | false | Reuse answers for unchanged sites |

## 8. Output contract

No output keys were added or removed. The facts and evidence appear in existing text fields:

- `review_reasons`: for example `Ambiguous refund policy detected (Confidence: 0.70) - refunds are at the
  merchant's discretion. Evidence: "Any returns after 30 days are in store credit only if ..."`
- `product_industry_match.details`: declared industry, off-category products, second industry.
- `llm_validation_notes`: every check that changed a confidence, and any confidence key the model left out.

## 9. Evaluation

`data/labels_template.csv` now also has `declared_mcc` and `product_match` columns. Run:

```
python -m mris.eval.run_eval data/labels_dev.csv 3
```

The output adds `mcc_accuracy`, `naics_accuracy`, `product_mismatch` (precision / recall, mismatch = positive)
and `stability` (share of sites with the same answer in all repeated runs) to the existing routing and
per-flag metrics.

## 10. Limitations

- Accuracy is **not yet measured**: there is no labelled data set. Label 50-100 sites before tuning
  `max_delivery_days` or the confidence threshold.
- Confidence starts from the model's own number. The caps and factors send unsupported answers to review, but
  the scores are not probabilities until a calibration file has been fitted on labelled data.
- Restricted-goods keywords are a first pass: products named only in images, or with words not in
  `restricted_goods.yaml`, are found only if they appear in the extract the model sees.
- Facts come from the same model as the verdict, so a model that misreads the page can be consistently wrong.
  The evidence check catches invented quotes, not misread ones.
- Results depend on the crawler finding the right pages (for example, a promotions page picked as the
  shipping page leaves delivery undecided).
