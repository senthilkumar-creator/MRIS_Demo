# LLM Validation Plan

## 1. Purpose

MRIS uses a language model to read merchant websites and report facts: the industry, whether the products match it,
the refund and delivery terms, and whether restricted goods are sold. Code then turns those facts into risk flags
and a routing decision. This plan defines how the LLM part is validated: what is measured, on which data, the
reference levels each measure is compared with, and how the checks are repeated when the prompt, the model or the settings change.

It brings together material that exists elsewhere:

| Topic | Where |
|---|---|
| How the LLM layer works | `docs/llm_detection_layer.md` |
| How sites are labelled | `docs/labelling_guide.md` |
| Routing and the confidence threshold | `docs/triage_decision_engine.md` (section 6.1: threshold evaluation) |
| Results of the first evaluation | `docs/evaluation_report.md` |

## 2. What Is Validated

| LLM output | Used for | Compared with |
|---|---|---|
| Industry (number from `config/industries.yaml`; MCC and NAICS by lookup) | `industry_classification` | label `mcc`, `naics` |
| Product / industry match | review when not a match | label `product_match` |
| Refund facts and verdict | `ambiguous_refund_policy` flag | label flag |
| Delivery facts and verdict | `delayed_delivery` flag | label flag |
| Restricted goods and categories | `restricted_goods` flag | label flag |
| Confidence for each field | low confidence sends a site to review | whether the answer was correct |

Three rule-based flags are reported in the same evaluation, because they share the routing decision: missing Terms
of Service, missing contact information, and no refund or delivery text at all. They involve no LLM.

The **routing decision** (HUMAN_REVIEW / NO_HUMAN_REVIEW) is validated end to end, because it is what an
onboarding team acts on.

## 3. Validation Layers

Validation happens at four levels, from cheapest to most expensive.

### 3.1 Automated tests (every change, no model)

`python -m pytest -q` runs the full suite (more than 250 tests) with a mocked model. For the LLM layer
they cover:

- parsing of the model's JSON, including missing keys, wrong types and invalid industry numbers
  (`test_llm_parsing.py`);
- decisions from extracted facts, evidence checks, declared industry, unknown industry
  (`test_llm_detection.py`);
- restricted goods, confidence scoring, calibration, caching (`test_llm_restricted_confidence_speed.py`);
- rate limits: pacing, retries, the daily limit (`test_llm_pacing.py`);
- the evaluation scripts themselves (`test_eval_report.py`, `test_select_label_sites.py`).

**Pass criterion:** all tests pass before a change is merged.

### 3.2 Checks on every answer (every site, at run time)

The code does not take the model's verdict on trust (`src/mris/llm/judgements.py`, `confidence.py`):

| Check | Effect |
|---|---|
| Evidence quote not found in the website text | confidence capped at 0.5, so the site goes to review |
| Verdict disagrees with the facts the model extracted (for example a 30-day window and a return process, but "ambiguous") | the facts decide; confidence capped |
| Return window in the text that the model did not report | confidence capped |
| Delivery risk without a long delivery time or undated pre-orders | answer treated as unknown (review, no flag) |
| Restricted-goods keywords found by the rules but not confirmed by the model | confidence capped |
| No evidence given, or no refund / shipping page crawled | confidence lowered (x0.85) |
| Invalid JSON, missing keys, server errors | retried; then the site goes to review with the reason |

Every adjustment is written to `llm_validation_notes` in the output, so a reviewer can see why a site was sent to
them.

### 3.3 Evaluation against hand labels (after any change to the prompt, model or settings)

The main validation: MRIS runs on labelled sites and its output is compared with the labels (section 5).

### 3.4 Comparing models or prompts (before switching)

`scripts/llm_benchmark.py` crawls each site once and sends the identical prompt to several models, so differences
come from the model. It reports speed, tokens, parse failures and, with `--labels`, accuracy.

```
python scripts/llm_benchmark.py --models openai/gpt-oss-20b,<other model> --labels data/labels_dev.csv --repeats 3
```

**Rule:** a new model is adopted only if it keeps every measure of section 6 at or above Low on the development
set, and improves at least one of them.

## 4. Data

### 4.1 Labelled sets

| Set | Sites | Use |
|---|---|---|
| Development set: `data/List_100SItes_ManualData.csv` | 101 | Tuning (threshold, prompt wording, detection and crawler changes) and all reported figures |

**Scope.** Only this set is labelled. A separate test set (`data/labels_test.csv`, 50 sites selected) and a
double-check set for labeller agreement (`data/labels_double_check.csv`, 25 sites) were planned but are out of scope
for this project (decided December 2026). The files and `scripts/select_label_sites.py` remain for later use.

The sites were chosen by `scripts/select_label_sites.py select`, which balances likely-risky and ordinary sites and
limits sites per brand. Labels follow `docs/labelling_guide.md`. The development set has 56 HUMAN_REVIEW and 45
NO_HUMAN_REVIEW labels.

**Consequence:** settings tuned on a set look better on that set than they are. All figures in this plan and in
`evaluation_report.md` come from the same 101 sites used for tuning, so they are likely somewhat optimistic for new
sites. The threshold check (`triage_decision_engine.md` section 6.1) used a 63 / 32 split of the set as a partial
safeguard. If an unbiased figure is needed later, labelling a second set is the first step.

### 4.2 Label quality

- Each label file passes the checklist in section 6 of the labelling guide.
- Each site was labelled by one reviewer. **Agreement between labellers was not measured** (out of scope, see 4.1);
  if it is measured later, use `python scripts/select_label_sites.py agreement <labels> <second labels>` and treat
  columns below about 80% agreement as needing clearer rules in the labelling guide.
- Labels that the evaluation shows to be doubtful are re-checked against the live site and corrected, with a note in
  the label file. Corrected in December 2026: mineolafashion.com (Terms of Service), and contact information for ikea.co.id,
  silvan.dk, coop.dk, nemlig.com and webstore.com.br. Industry labels that differ from the guide were reviewed and kept
  (`evaluation_report.md` section 15). Open cases: lidl.de (restricted goods) and toyco.co.nz (industry 27, Hardware).

## 5. Metrics

All metrics come from `src/mris/eval/metrics.py`. They are reported for all sites, and separately for the sites
that could be fetched (a site that cannot be fetched always goes to review and says nothing about the LLM).

| Metric | Definition | Why |
|---|---|---|
| **False-negative rate** | Share of sites labelled HUMAN_REVIEW that MRIS sends to NO_HUMAN_REVIEW | **Priority metric.** A missed risky merchant costs far more than an extra review. |
| Routing agreement | Share of sites where MRIS and the label agree | Overall usefulness |
| Automation rate | Share of sites labelled NO_HUMAN_REVIEW that MRIS also sends to NO_HUMAN_REVIEW | Work taken off the reviewers |
| Review share | Share of sites MRIS sends to review, compared with the labelled share | Reported for context; the automation rate measures the same workload more directly |
| Precision / recall / F1 per flag | For each of the five risk flags | Which checks are reliable |
| MCC / NAICS accuracy | Share of sites with exactly the labelled code | Industry classification |
| Product-mismatch precision / recall | Mismatch is the positive class | Only measurable once the labels contain mismatches |
| Confidence reliability | Accuracy per confidence band, and Brier score per field | Whether confidence means what it says |
| Stability | Share of sites with the same answer in every one of 3 runs | LLM answers can vary between runs |
| Parse failures | Share of fetched sites whose LLM answer could not be used | Robustness of the prompt and model |

## 6. Measures and Reference Levels

The sponsor set no targets and asked the team to measure the system and define the measures. This plan therefore
does not give a single pass / fail target per measure. Each measure is read against **three reference levels**, and
other targets (for example a sponsor's, later) can be compared with the same measures.

| Level | Meaning | How it is set |
|---|---|---|
| **High** | Goal for a production-ready system | Cost of errors and good practice (section 6.4) |
| **Mid** | What MRIS achieves now | Latest accepted evaluation; currently the third evaluation, after policy-page discovery (December 2026, 93 fetched sites, `docs/evaluation_report.md` section 14) |
| **Low** | Minimum acceptable; a result below it is a regression | Mid made worse by about the run-to-run variation: 5 percentage points, or 0.05 for precision and recall. The false-negative rate's Low is fixed at 5%. |

A change to the prompt, model or settings must keep every measure at or above **Low**. When a change is accepted,
its results become the new **Mid**, and Low moves with it.

### 6.1 Routing

| Measure | Better | High | Mid | Low |
|---|---|---|---|---|
| False-negative rate (risky sites approved) | lower | ≤ 2% | 1.8% | ≤ 5% |
| Automation rate (low-risk sites approved without review) | higher | ≥ 50% | 24.3% | ≥ 19.3% |
| Routing agreement with the labels | higher | ≥ 75% | 69% | ≥ 64% |

### 6.2 Risk flags

High for every flag: recall ≥ 0.80 and precision ≥ 0.60.

| Flag | Mid recall | Low recall | Mid precision | Low precision |
|---|---|---|---|---|
| Missing Terms of Service | 0.95 | 0.90 | 0.70 | 0.65 |
| Ambiguous refund policy | 0.80 | 0.75 | 0.67 | 0.62 |
| Delayed delivery | 0.46 | 0.41 | 0.69 | 0.64 |
| Missing contact information | 0.67 | 0.62 | 0.31 | 0.26 |
| Restricted goods | 0.13 | 0.08 | 0.25 | 0.20 |

The contact row was updated in December 2026 after the help-centre rule and the label corrections: the flag comes
from a rule, so it was measured on the saved crawl of the 101 sites without the LLM (`evaluation_report.md` section 15).

### 6.3 Industry and confidence

| Measure | High | Mid | Low |
|---|---|---|---|
| MCC exact accuracy | ≥ 70% | 40% | ≥ 35% |
| NAICS exact accuracy | ≥ 70% | 44% | ≥ 39% |
| Accuracy of answers with confidence ≥ 0.9: industry | ≥ 85% | 50% | ≥ 45% |
| Same, for product match / refund / delivery / restricted goods | ≥ 85% | 100% / 95% / 89% / 93% | ≥ 95% / 90% / 84% / 88% |

**Measured without levels yet**

| Measure | Why |
|---|---|
| Stability over 3 runs | Not measured yet; the first measurement becomes Mid |
| Parse failures | To be separated from fetch problems in the next report; the first measurement becomes Mid |
| Time and tokens per site | Set by the provider's limits (for example the free tier's daily token limit), not by the LLM's quality |

### 6.4 How the High levels were chosen

- **False-negative rate ≤ 2%.** Approving a risky merchant is the costliest error, so this level is the strictest
  and is set below what MRIS already achieves. Every false negative is investigated, whatever the rate.
- **Automation rate ≥ 50%.** The tool is useful when it takes at least half of the routine low-risk sites off the
  reviewers.
- **Routing agreement ≥ 75%, flag recall ≥ 0.80 and precision ≥ 0.60.** A clear improvement on the current results.
  Recall is set higher than precision because a missed risk costs more than an extra review. Agreement between
  labellers was not measured (section 4.2). For judgement-based flags such as an ambiguous refund policy, two
  labellers may agree less often than these levels, and MRIS cannot be expected to agree with one labeller more
  often than two labellers agree with each other.
- **MCC / NAICS ≥ 70%.** Exact codes are strict; neighbouring codes such as 5311 / 5399 are hard to tell apart even
  for reviewers.
- **Accuracy ≥ 85% at confidence ≥ 0.9.** A high confidence should mean a mostly correct answer.

### 6.5 Reading the results

- On sets of about 100 sites, one site is about one percentage point. Differences of one or two sites are not
  conclusive.
- Where Mid is already above High (for example Terms of Service recall), the measure only has to stay above Low.
- Below Low on any measure: the change is not accepted until the cause is understood. For the false-negative rate this
  applies to every new missed site, even within Low.

**History of Mid.** First evaluation (December 2026, 95 fetched sites): false-negative rate 3.6%, automation rate
17.5%, routing agreement 63%. The detection fixes described in `evaluation_report.md` section 13 kept every measure
at or above that run's Low levels, so the second evaluation became Mid. The false-negative rate (1.8%) reaches the
High level. Policy-page discovery in the crawler (section 14 of the report) kept every measure at or above those Low
levels, so the third evaluation became Mid; two labels were corrected after checking the live sites. Its automation
rate and agreement are lower only because two more sites are now fetched; on the same 91 sites routing is unchanged,
while delivery and refund precision rose.

## 7. Procedure

### 7.1 Running an evaluation

```
python -m mris.eval.run_eval data/List_100SItes_ManualData.csv          # one run
python -m mris.eval.run_eval data/List_100SItes_ManualData.csv 3        # three runs, adds stability
python scripts/eval_report.py data/List_100SItes_ManualData.csv <predictions.csv>   # report figures
```

- **Free-tier budget:** Groq's free tier allows 200,000 tokens per day, about 100 sites. One run of the development
  set uses most of a day's budget, and three runs for stability need three days or a paid tier. A run that reaches
  the daily limit stops LLM calls with a clear reason; the affected sites are re-run later with the same code.
- **Save the predictions** of every evaluation that is reported, so the figures can be recomputed and compared
  without new LLM calls (as in `data/eval_101_predictions.csv`).
- Record the date, the model, the commit and any settings that differ from `config/config.yaml`.

### 7.2 When to re-validate

| Change | Required |
|---|---|
| Prompt wording, fact definitions, judgement rules | Tests + evaluation on the development set |
| Model or provider | Benchmark (3.4) + evaluation on the development set |
| Confidence threshold, factors or caps | Re-route the saved predictions; evaluation only if facts are affected |
| Crawler or text selection (changes what the model reads) | Evaluation on the development set |
| Before a final report or release | Evaluation on the development set, with 3 runs for stability |

### 7.3 Before and after comparisons

A change is judged on the sites that have a valid answer in both runs (paired comparison), so sites that failed
for unrelated reasons, such as a rate limit, do not distort it. Decisions that change are inspected one by one:
for every new false negative the cause is found before the change is accepted. An example is bushiroad-store.com in
the second run, which led to the unknown-industry rule.

### 7.4 Confidence calibration

Raw confidence ranks answers but is not a probability. Calibration is **out of scope**: a calibration fitted on the
101 sites could not be checked on sites it was not fitted on (section 4.1), so MRIS uses raw scores with the 0.7
threshold evaluated in `triage_decision_engine.md` section 6.1. If a second set is labelled later:

1. fit the calibration on the development set:
   `python -m mris.eval.run_eval data/List_100SItes_ManualData.csv --write-calibration config/calibration.yaml`
2. check it on the second set (accuracy per band should match the calibrated confidence);
3. evaluate the threshold again with calibrated scores, using the method of `triage_decision_engine.md`
   section 6.1.

The industry field needs this most: answers with confidence 0.9 or more are right only 54-56% of the time (both evaluations).

## 8. Reporting

Each reported evaluation states:

- data set, number of sites, number fetched, labelled review share;
- model, settings that differ from the defaults, commit, date;
- the metrics of section 5 against the reference levels of section 6 (High, Mid, Low);
- every false negative, with its cause;
- the main causes of extra reviews;
- what changed since the previous evaluation, as a paired comparison.

`docs/evaluation_report.md` is the template.

## 9. Limitations

- **Small sets.** With about 100 sites, rare cases are thin: 8 sites labelled with restricted goods and no product
  mismatches. More sites, chosen for those cases, are needed for meaningful figures on them.
- **Labels from one person per site.** Agreement between labellers was not measured (section 4.1), so label errors
  are part of the measured error. Several labels also conflict with the labelling guide (for example marketplaces
  labelled "Department and general merchandise"); the team reviewed them and kept the labels, so they count as
  MRIS errors. `evaluation_report.md` section 15 lists them.
- **Crawl coverage limits the LLM.** The model can only judge the text it receives. Several errors attributed to
  the LLM come from policy pages the crawler did not reach. Crawler changes are validated with the same procedure.
- **Free-tier budget.** Repeated runs and the 10,000-site evaluation need a paid tier or another provider.
- **Mostly large retailers.** The sets over-represent large, bot-protected sites compared with typical small
  merchants.

## 10. Status Against the Plan

| Step | Status |
|---|---|
| Automated tests for the LLM layer | Done (part of the full test suite) |
| Run-time checks on every answer | Done |
| Development set labelled (101 sites) | Done |
| First evaluation and report | Done (`evaluation_report.md`) |
| Threshold evaluated on labelled data | Done (`triage_decision_engine.md` section 6.1) |
| Second evaluation after detection fixes | Done (`evaluation_report.md` section 13) |
| Third evaluation after policy-page discovery | Done (`evaluation_report.md` section 14; 26 changed sites re-run) |
| Labeller agreement on the double-check set | Out of scope (one labelled set, section 4.1) |
| Test set labelled and evaluated | Out of scope; figures come from the development set (section 4.1) |
| Stability over 3 runs | Open (budget) |
| Confidence calibration fitted and checked | Out of scope (needs a second labelled set, section 7.4) |
| Reference levels defined (section 6) | Done; Mid from the third evaluation |
