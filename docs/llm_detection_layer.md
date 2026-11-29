# LLM-Based Detection Layer

## 1. Purpose

The LLM layer answers four questions about each merchant website that simple rules cannot settle:

| Task | Output field |
|---|---|
| Industry classification (MCC / NAICS) | `industry_classification` |
| Product / industry match | `product_industry_match` |
| Refund policy ambiguity | `risk_flags.ambiguous_refund_policy` |
| Delayed delivery timeline risk | `risk_flags.delayed_delivery` |

(Restricted goods uses the same call and is unchanged.)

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

All four tasks still use **one LLM call per site**, because of hosted-model rate limits and the
100-sites-in-60-seconds target. The answer is longer, so `llm.max_output_tokens` is 600.

## 3. Pipeline

```
scraper -> clean.py (relevant passages) -> rules (policy present?) -> ONE LLM call -> parse_llm_json
        -> judgements.apply_checks (evidence, facts -> decisions, consistency) -> decision engine -> SiteResult
```

Questions the rules already settle are not asked: no refund text on the site means "missing refund policy"
(rule), and no delivery text means delivery is not asked.

## 4. The four tasks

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
(default 14) -> **risk**; otherwise **no risk**. If no time is stated, the model's verdict is used. When the
site has no delivery text at all, the question is not asked; the existing rule then flags "no delivery
information" for industries marked `physical` in the table.

## 5. Configuration (`config/config.yaml`)

| Setting | Default | Meaning |
|---|---|---|
| `decision.max_delivery_days` | 14 | Stated delivery time above this = delivery risk |
| `decision.evidence_check` | true | Turn the evidence / fact checks on or off |
| `decision.unverified_confidence_cap` | 0.5 | Confidence when evidence is missing from the page or verdict and facts disagree |
| `llm.max_output_tokens` | 600 | Room for facts and quotes (doubled automatically if an answer is cut off) |

## 6. Output contract

No output keys were added or removed. The facts and evidence appear in existing text fields:

- `review_reasons`: for example `Ambiguous refund policy detected (Confidence: 0.70) - refunds are at the
  merchant's discretion. Evidence: "Any returns after 30 days are in store credit only if ..."`
- `product_industry_match.details`: declared industry, off-category products, second industry.
- `llm_validation_notes`: every check that changed a confidence, and any confidence key the model left out.

## 7. Evaluation

`data/labels_template.csv` now also has `declared_mcc` and `product_match` columns. Run:

```
python -m mris.eval.run_eval data/labels_dev.csv 3
```

The output adds `mcc_accuracy`, `naics_accuracy`, `product_mismatch` (precision / recall, mismatch = positive)
and `stability` (share of sites with the same answer in all repeated runs) to the existing routing and
per-flag metrics.

## 8. Limitations

- Accuracy is **not yet measured**: there is no labelled data set. Label 50-100 sites before tuning
  `max_delivery_days` or the confidence threshold.
- Confidence is still self-reported by the model; the caps make unverifiable answers go to review but do not
  calibrate it.
- Facts come from the same model as the verdict, so a model that misreads the page can be consistently wrong.
  The evidence check catches invented quotes, not misread ones.
- Results depend on the crawler finding the right pages (for example, a promotions page picked as the
  shipping page leaves delivery undecided).
