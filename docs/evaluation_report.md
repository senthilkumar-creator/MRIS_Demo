# Evaluation Report: 101 Labelled Merchant Websites

## 1. Summary

MRIS was run on 101 real merchant websites that the team labelled by hand. Its routing decisions, risk flags and
industry codes were compared with the labels. Sections 1-12 describe the first run. Section 13 describes a second
run after four detection fixes: false-negative rate 3.6% to 1.8%, automation rate 17.5% to 25.7%. Section 14
re-runs the 26 sites whose crawled pages changed after policy-page discovery: routing unchanged on the same
sites, delivery precision 0.58 to 0.69, refund precision 0.62 to 0.67. Section 17 adds a paid-tier run (101 sites in 37.9 s)
and five repeated runs on identical saved pages: 91-93% of sites routed the same way every time, and failed LLM
answers were removed by two fixes. Section 18 reports the run over 10,000 unlabelled shop sites: 97.5%
assessed in 5.8 hours, 84.8% sent to review.

| Measure | Result | Comment |
|---|---|---|
| Sites fetched and assessed | 95 of 101 (94%) | 5 robots.txt unavailable, 1 timeout |
| **False-negative rate** (risky sites MRIS would approve) | **3.6%** (2 of 55) | Priority metric: low, as intended |
| Routing agreement with the labels | 63% | Disagreements are almost all extra reviews |
| Share sent to human review | 90.5% (labels: 58%) | Too high: see section 5 |
| MCC accuracy (exact code) | 45% | Many mix-ups between neighbouring codes |
| NAICS accuracy (exact code) | 48% | Follows the MCC result (looked up from the same industry) |
| Speed on the Groq free tier | about 9 s per site (LLM step) | Crawl and rules now take 23 s for 101 sites (section 10); the LLM token limit decides: 100 sites in 60 s needs a paid tier |

**Main findings**

1. MRIS is **safe but over-cautious**. Only 2 risky sites were approved, but 33 sites that the reviewers approve were
   sent to review.
2. The extra reviews come from **false risk flags and missing policy text**, not from the confidence threshold. Changing
   the threshold cannot fix them (see `triage_decision_engine.md` section 6.1).
3. The weakest checks are **contact information** (precision 0.23), **delivery risk** (precision 0.44, recall 0.51) and
   **restricted goods** (recall 0.14).
4. **Industry confidence is over-confident.** Answers with confidence 0.9-1.0 have the right MCC only 56% of the time.

## 2. Set-up

| Item | Value |
|---|---|
| Labelled data | `data/List_100SItes_ManualData.csv`: 101 sites, labelled using `docs/labelling_guide.md` |
| Label balance | 56 HUMAN_REVIEW, 45 NO_HUMAN_REVIEW. On the 95 fetched sites: 55 / 40 |
| Run date | December 2026 |
| Model | Groq `openai/gpt-oss-20b`, reasoning effort low, temperature 0, one call per site |
| Settings | `config/config.yaml` as merged on `main`; confidence threshold 0.7, delivery limit 14 days, domain age 180 days |
| Saved predictions | `data/eval_101_predictions.csv` (one row per site, as written by `results_to_dataframe`) |

The first run hit the Groq rate limit for 24 sites. Those sites and two others (26 in all) were run again one at a
time, and the saved predictions combine both runs. The rate-limit bug was fixed afterwards (pull request #16). The
labels were corrected in a few places after the run (for example curiada.com), and all figures here use the corrected
labels.

**Reproduce the figures** (no crawling or LLM calls needed):

```
python scripts/eval_report.py data/List_100SItes_ManualData.csv data/eval_101_predictions.csv
```

**Run the whole evaluation again** (crawls and calls the LLM; about 15 minutes on the free tier):

```
python -m mris.eval.run_eval data/List_100SItes_ManualData.csv
```

Unless stated otherwise, the figures below are for the **95 fetched sites**. A site that cannot be fetched is always
sent to review, so including it says nothing about the detection quality.

## 3. Coverage

| Fetch status | Sites |
|---|---|
| ok | 95 |
| robots_unavailable | 5 (kmart.co.nz, swatch.com, dorothyperkins.com, bedbathandbeyond.com, reebok.com) |
| timeout | 1 (forever21.com) |

"robots_unavailable" means the site's robots.txt could not be read, usually because bot protection blocked it. MRIS does
not crawl such sites and routes them to review.

## 4. Routing

| | Labels: review | Labels: no review |
|---|---|---|
| **MRIS: review** | 53 | 33 |
| **MRIS: no review** | **2** (false negatives) | 7 |

- **False-negative rate 3.6%** (2 of 55 risky sites).
- **Routing agreement 63%** (60 of 95).

**The two missed risky sites**

| Site | Label | Why MRIS missed it |
|---|---|---|
| marksandspencer.com | Restricted goods (wine, alcohol) | Classified as clothing with confidence 0.9 and no flags. The wine shop is on pages the crawler did not reach. |
| internationaljock.com | Delayed delivery | Delivery judged fine with confidence 0.9. The crawled text did not contain the slow delivery times the reviewer found. |

In both cases MRIS was confident and raised no flag. The evidence was on the site but not in the text MRIS read, so
these are crawl coverage problems.

## 5. Why 90% of sites go to review

Review causes on the 95 fetched sites (a site can have several):

| Cause | Sites |
|---|---|
| Low LLM confidence | 69 |
| No refund policy found (rule) | 44 |
| Missing Terms of Service (rule) | 33 |
| Missing contact information (rule) | 30 |
| Inconclusive LLM answer | 26 |
| Delivery risk (LLM) | 23 |
| No delivery information found (rule) | 22 |
| Ambiguous refund policy (LLM) | 16 |
| Product / industry mismatch or unclear | 7 |
| Invalid LLM output | 5 |
| Restricted goods | 3 |

For the **33 extra reviews** (MRIS reviews, the labels do not), 32 include low confidence, but **only 2 have no other
cause**. The others also carry a delivery flag (14), a refund flag (16), an inconclusive answer (12), a missing-contact
flag (7) or a missing-Terms flag (5) that the labels do not have. A lower confidence threshold therefore changes
little. Of 40 routing settings tried, the best that keeps false negatives low cuts reviews from 90.5% to about 84%.
Full analysis: `docs/triage_decision_engine.md` section 6.1.

## 6. Risk flags

| Flag | Decided by | Precision | Recall | F1 | TP / FP / FN |
|---|---|---|---|---|---|
| Missing Terms of Service | rules | 0.70 | 1.00 | 0.82 | 23 / 10 / 0 |
| Ambiguous refund policy | rules + LLM | 0.58 | 0.88 | 0.70 | 35 / 25 / 5 |
| Delayed delivery | rules + LLM | 0.44 | 0.51 | 0.48 | 20 / 25 / 19 |
| Missing contact information | rules | 0.23 | 0.64 | 0.34 | 7 / 23 / 4 |
| Restricted goods | rules + LLM | 0.25 | 0.14 | 0.18 | 1 / 3 / 6 |

A false positive costs an extra review. A false negative can let a risky merchant through, unless another flag sends
the site to review anyway (which is why the routing false-negative rate is much lower than the flag miss rates).

**What goes wrong**

- **Missing Terms of Service / contact information.** These are rules, so their errors are crawl coverage: the page or
  the contact details exist but were not among the pages MRIS fetched (for example a contact form behind JavaScript,
  or a "Help" page that is not linked from the home page). Some sites returned an almost empty page, for example a
  bot-protection challenge, which counts as "ok" but lacks every policy (gymshark.com, harveynorman.com.au,
  wayfair.ca). Contact information has the lowest precision of all flags.
- **Ambiguous refund policy.** 12 of the 25 false flags come from the rule "no refund text found", where the policy
  exists on a page that was not crawled. The other 13 come from the LLM. Most say "no return window stated" when the
  window is on another page, and a few quote marketing text as evidence.
- **Delayed delivery.** 19 of the 25 false flags are raised by the LLM, mostly at confidence 0.26-0.60 and with evidence
  that is not a delivery time (delivery days of the week, free-shipping offers, a job advert). Only the cases where a
  delivery time was extracted (for example "up to 8-10 weeks" for furniture) are well founded.
- **Restricted goods.** 6 of the 7 labelled sites were missed. The restricted products (alcohol at supermarkets,
  for example) are on category pages the crawler does not visit. The restricted-goods label of lidl.de should be
  checked again.

## 7. Industry classification (MCC / NAICS)

| | Correct | Accuracy |
|---|---|---|
| MCC, exact code | 43 of 95 | 45% |
| NAICS, exact code | 46 of 95 | 48% |

Most common mix-ups (label → MRIS):

| Label MCC | MRIS MCC | Sites | Comment |
|---|---|---|---|
| 5311 Department stores | 5399 Misc. general merchandise | 6 | Neighbouring codes; reviewers also find these hard to tell apart |
| 5311 Department stores | none | 2 | LLM output invalid or "Other" |
| 5719 Home furnishings | 5251 Hardware | 2 | |
| 5816 Digital games | 5732 Electronics | 2 | Game stores selling consoles |
| 5814 Fast food | 5812 Restaurants | 2 | Neighbouring codes |
| 5942 Book stores | 5399 Misc. general merchandise | 2 | |
| 5734 Computer software | 5732 Electronics | 2 | |

About one error in five is between neighbouring codes for the same kind of business. Exact-code accuracy is the
strict measure, and a merchant onboarding team would usually accept either code of such a pair. Examples are
department store vs. general merchandise, and fast food vs. restaurant. Clearer category descriptions in
`config/industries.yaml` for these pairs would help both the model and the reviewers.

**Product / industry match.** None of the labelled sites is a mismatch, so precision and recall cannot be measured.
MRIS reported "no match or unclear" for 12 sites, all with confidence 0. In these the crawled text was too thin: the
model answered "Other or unclear", or there was no text to analyse. None is a real mismatch claim.

## 8. Confidence reliability

Do the confidence scores mean what they say? Accuracy per confidence band on the fetched sites:

| Field | Confidence 0.9-1.0: sites, accuracy | Below 0.5: sites, accuracy | Brier score (lower is better) |
|---|---|---|---|
| Industry | 68, 56% | 13, 8% | 0.35 |
| Product match | 80, 100% | 12, 0% | 0.01 |
| Refund | 14, 100% | 24, 58% | 0.31 |
| Delivery | 14, 93% | 34, 41% | 0.28 |
| Restricted goods | 28, 89% | 54, **96%** | 0.56 |

- **Refund and delivery:** high confidence is trustworthy. Low confidence correctly marks the uncertain answers.
- **Industry:** over-confident. A calibration map (`run_eval --write-calibration`) would lower these scores to match
  observed accuracy, but it should be fitted on a different labelled set than the one used to check it.
- **Restricted goods:** the scores are reversed. Answers with confidence below 0.5 are 96% correct. For "no restricted
  goods" answers the model reports the chance that restricted goods are sold (about 0.1), not how sure it is. The prompt
  wording for `restricted_conf` should be fixed. This sends about one extra site to review.

## 9. Results by industry

*First evaluation. Section 16 has the same table for the third evaluation, with false positives and negatives.*

By the labelled industry (fetched sites only). "Missed" = risky site sent to NO_HUMAN_REVIEW.

| Industry | Sites | MCC correct | Label review | MRIS review | Missed |
|---|---|---|---|---|---|
| Clothing and accessories | 22 | 16 | 9 | 16 | 2 |
| Department and general merchandise | 12 | 1 | 7 | 12 | 0 |
| Consumer electronics and appliances | 10 | 7 | 5 | 10 | 0 |
| Cosmetics and beauty products | 7 | 5 | 2 | 6 | 0 |
| Grocery and food stores | 5 | 4 | 4 | 4 | 0 |
| Computers and software (retail) | 4 | 2 | 3 | 4 | 0 |
| Toys, hobbies and games | 4 | 1 | 4 | 4 | 0 |
| Fast food and takeout | 3 | 0 | 2 | 3 | 0 |
| Furniture and home furnishings | 3 | 3 | 2 | 3 | 0 |
| Home decor and housewares | 3 | 0 | 3 | 3 | 0 |
| Online marketplace or mixed general goods | 3 | 1 | 3 | 3 | 0 |
| Pet supplies | 3 | 2 | 2 | 2 | 0 |
| Books and music (physical) | 2 | 0 | 0 | 2 | 0 |
| Digital games and apps | 2 | 0 | 1 | 2 | 0 |
| Digital media (music, video, ebooks) | 2 | 0 | 2 | 2 | 0 |
| Fitness clubs and gyms | 2 | 0 | 0 | 2 | 0 |
| Hardware and home improvement | 2 | 0 | 1 | 2 | 0 |
| 6 other industries with 1 site each | 6 | 1 | 5 | 6 | 0 |

- Clothing and electronics, the largest groups, are classified well (73% and 70% exact MCC).
- Department and general merchandise is almost always wrong (1 of 12). This is the 5311 / 5399 pair from section 7.
- Most groups have only 1-4 sites, too few for conclusions per industry. The planned larger evaluation is needed
  for that.

## 10. Speed

| Run | Sites | Time | Per site |
|---|---|---|---|
| Benchmark before the rate-limit fix (`docs/performance_testing.md`) | 100 | 243.5 s | 2.4 s, but 30 fetch failures and rate-limit failures |
| Live check after the rate-limit fix, 6 parallel LLM calls | 15 | 134 s | 8.9 s, no failures |

On the Groq free tier (8,000 tokens per minute) one site uses about 1,000-2,000 tokens. That limits throughput to
roughly one site every 9 seconds, whatever the code does. The target of 100 sites in 60 seconds needs about 150,000
tokens per minute, which means a paid tier or another provider. The same code runs 6 calls in parallel without
waiting when the budget allows it.

**Update (December 2026): crawl and rules.** HTML parsing now runs in worker processes and parses each page more
cheaply (`docs/TASKS_1_TO_3_IMPLEMENTATION.md` section 3.3). Crawling the 101 sites with cleaning and rules, without
the LLM, takes about 23 s with 30 sites at once (before: 120-290 s). The 60-second target is now limited only by the
LLM step: about 2,000 tokens per site means about 200,000 tokens for 100 sites, which is the free tier's whole daily
allowance and at 8,000 tokens per minute at least 25 minutes.

## 11. Limitations

- **One labelled set.** The 101 sites were used both to tune MRIS (threshold, prompt, detection fixes, crawler) and
  to measure it (the threshold check used a 63 / 32 split), so the figures are likely somewhat optimistic for new
  sites. A separate test set was planned but is out of scope (`llm_validation_plan.md` section 4.1).
- **Small groups.** Most industries have fewer than 5 sites. Restricted goods has 7 positive labels.
- **No product mismatches** in the labels, so that check is not evaluated.
- **Labels.** Each site was labelled by one reviewer. A few labels are questionable (lidl.de restricted goods,
  toyco.co.nz industry 27 Hardware), and agreement between
  reviewers was not measured (out of scope).
- **One run.** LLM answers vary slightly between runs. Stability (`run_eval ... 3`) was not measured in this run.
- **Mostly large retailers.** Large retailers use bot protection and many pages, which makes crawling harder than for
  the typical small merchant.

## 12. Recommended Next Steps

In order of expected effect on the review share, without raising the false-negative rate:

1. **Crawl coverage of policy pages.** Find refund, shipping, contact and Terms pages through footer links, sitemap.xml
   and common paths (`/returns`, `/shipping`, `/contact`). This addresses most false refund, contact and Terms flags, and
   both missed sites.
2. **Delivery risk only from facts.** Raise the flag only when a delivery time over the limit, or pre-orders without
   dates, are extracted. Otherwise treat the answer as uncertain.
3. **Fix the `restricted_conf` wording** in the prompt (certainty of the answer, not the probability of restricted goods).
4. **Clarify neighbouring industry codes** (5311 / 5399, 5812 / 5814, 5732 / 5734) in `config/industries.yaml`.
5. **A second labelled set** would give unbiased final figures and allow confidence calibration. It is out of scope
   for this project (`llm_validation_plan.md` section 4.1).

After changes 1-3, run this evaluation again with the same command and compare with this report.

## 13. Second Evaluation: After the Detection Fixes

### 13.1 What changed

The same 101 sites were assessed again (December 2026) after four changes:

1. The prompt defines `restricted_conf` as certainty, not as the chance that restricted goods are sold (step 3 of
   section 12).
2. Delivery risk is raised only from facts: a delivery time over 14 days, or pre-orders without dates. A risk verdict
   without such facts becomes an inconclusive answer: the site still goes to review, but no flag is raised (step 2).
3. Sites whose industry is "Other or unclear" (no MCC) go to review, and count as possibly physical, so missing
   delivery information is still flagged.
4. A run that reaches the provider's daily limit stops LLM calls at once with a clear reason.

The crawler (step 1) and the industry descriptions (step 4) were not changed.

**How the run was done.** Groq's free tier allows 200,000 tokens per day, and the first attempt reached that limit.
The remaining sites were run again with the same code in several smaller runs over the following hours. Every site
has one valid result. Change 3 was added after part of the run, so it was applied to the saved results of 11 sites
classified "Other or unclear": they are routed to review, and the 6 without delivery text get the "no delivery
information" flag, as the code now does. Their saved review reasons do not yet contain the new "Industry could not
be determined" line.

Saved predictions: `data/eval_101_predictions_run2.csv`. Reproduce the figures with:

```
python scripts/eval_report.py data/List_100SItes_ManualData.csv data/eval_101_predictions_run2.csv
```

### 13.2 Results

91 sites were fetched (first run: 95; bot protection varies between runs). Figures for the fetched sites:

| Measure | First run | Second run |
|---|---|---|
| **False-negative rate** | 3.6% (2 sites) | **1.8%** (1 site) |
| **Automation rate** (low-risk sites approved) | 17.5% (7 of 40) | **25.7%** (9 of 35) |
| Routing agreement | 63% | **70%** |
| Share sent to review | 90.5% | 89.0% |
| Delivery precision / recall | 0.44 / 0.51 | **0.58** / 0.46 |
| Refund precision / recall | 0.58 / 0.88 | 0.62 / 0.85 |
| Terms of Service precision / recall | 0.70 / 1.00 | 0.70 / 1.00 |
| Contact information precision / recall | 0.23 / 0.64 | 0.22 / 0.64 |
| Restricted goods precision / recall | 0.25 / 0.14 | 0.25 / 0.13 |
| MCC / NAICS exact accuracy | 45% / 48% | 43% / 46% |
| Restricted goods: answers with confidence below 0.5 | 54 (96% correct) | **5** |
| Restricted goods: Brier score (lower is better) | 0.56 | **0.14** |
| Accuracy at confidence ≥ 0.9: industry / product match / refund / delivery / restricted | 56% / 100% / 100% / 93% / 89% | 54% / 100% / 100% / 93% / 92% |

On the 82 sites with a valid answer in both runs, the pattern is the same: false-negative rate 3.9% to 2.0%,
automation rate 19% to 23%, routing agreement 67% to 70%, delivery precision 0.47 to 0.58.

### 13.3 Findings

- **Delivery flags are more trustworthy.** False delivery flags fell from 25 to 13. Recall fell slightly (0.51 to
  0.46): verdicts without facts are now inconclusive answers, which still send the site to review.
- **Restricted-goods confidence now behaves as a confidence.** Correct "no restricted goods" answers come with 0.9 or
  more instead of about 0.1, so they no longer send sites to review as low confidence. Sites with low confidence as a
  review reason fell from 69 to 51.
- **Missed risky sites.** bushiroad-store.com, classified "Other or unclear" in this run, is caught by change 3.
  marksandspencer.com went to review, but for low confidence on delivery, not because the wine was found: the
  restricted-goods gap remains. internationaljock.com is still missed: its slow delivery times are not in the crawled
  text.
- **Extra reviews** (MRIS reviews, the labels do not) fell from 33 to 26. The remaining causes are mostly missing
  text: inconclusive answers (15), missing contact information (8), no refund policy found (6), missing Terms (5).
  That is the crawler work of section 12, step 1.
- **MCC accuracy** moved within run-to-run variation: 5 sites changed from right to wrong and 1 from wrong to right.
  Most are borderline cases (vinted.pl: clothing or marketplace; harveynorman.co.nz: electronics or computers;
  marksandspencer.com: clothing or department store). None of the changes touch the industry instructions.
  Stability over repeated runs has not been measured yet.

### 13.4 Against the reference levels

Measured against `docs/llm_validation_plan.md` section 6, every measure is at or above its Low level, so the changes
are accepted and these results become the new Mid. The false-negative rate (1.8%) reaches the High level (≤ 2%).
Delivery recall (0.46) is exactly at its Low level.

## 14. Third Evaluation: After Policy-Page Discovery

### 14.1 What changed

The crawler now finds policy pages that the home page does not link directly (`docs/TASKS_1_TO_3_IMPLEMENTATION.md`,
Task 2, Step 4): links on the merchant's whole site (with or without `www.`, help / support subdomains), one more
level of links for missing terms / refund / shipping / contact pages, and a few common paths such as `/terms` or
`/contact-us`, accepted only when the page's title or heading names the page type.

### 14.2 Method

A crawl-only run (no LLM) of the 101 sites before and after the change showed different crawled pages on **26 sites**.
On the other 75 the LLM receives the same input as in the second evaluation, so only the 26 were run again through the
full pipeline (same model and settings, one LLM call at a time) and their results replaced the second-evaluation
results for those sites: `data/eval_101_predictions_run3.csv`. Live sites change from day to day, so this is a close
estimate rather than a full re-run; a full run is part of the planned stability measurement.

Two labels were corrected after checking the live sites, and both evaluations below use the corrected labels:

- `mineolafashion.com`: missing Terms of Service, yes to **no** (the site links a "Terms & Conditions" page at
  `/terms-conditions/`).
- `ikea.co.id`: missing contact information, yes to **no** (customer-service contact page with a phone number).

```bash
python scripts/eval_report.py data/List_100SItes_ManualData.csv data/eval_101_predictions_run3.csv
```

### 14.3 Results (fetched sites)

| Measure | Second evaluation (91 sites) | Third evaluation (93 sites) |
|---|---|---|
| False-negative rate | 1.8% | 1.8% |
| Automation rate | 25.7% | 24.3% |
| Routing agreement | 70% | 69% |
| Delivery precision / recall | 0.58 / 0.46 | **0.69** / 0.46 |
| Refund precision / recall | 0.62 / 0.85 | **0.67** / 0.80 |
| Terms of Service precision / recall | 0.67 / 1.00 | 0.70 / 0.95 |
| Contact information precision / recall | 0.19 / 0.60 | **0.21** / 0.60 |
| Restricted goods precision / recall | 0.25 / 0.13 | 0.25 / 0.13 |
| MCC / NAICS exact accuracy | 43% / 46% | 40% / 44% |
| Accuracy at confidence ≥ 0.9: industry / product match / refund / delivery / restricted | 54% / 100% / 100% / 93% / 92% | 50% / 100% / 95% / 89% / 93% |

The second-evaluation figures differ slightly from section 13 (Terms precision, contact precision and recall) because
of the two corrected labels.

### 14.4 Findings

- **Routing did not change on the same sites.** On the 91 sites fetched in both evaluations, the false-negative rate,
  automation rate and routing agreement are identical. Two more sites are now fetched (`lazada.com.ph` and
  `overstock.com`, whose robots.txt could not be read before); both are labelled no review and MRIS sends them to
  review, which explains the lower automation rate and agreement.
- **Fewer false flags.** On the 26 sites, 17 flag changes now agree with the labels and 4 disagree. False delivery
  flags fell from 13 to 8 and false refund flags from 21 to 16 (for example herschel.com, dunkindonuts.com,
  sweelee.co.id), because the LLM now reads the refund and shipping pages.
- **Lost flags.** `booking.com` and `curiada.com`: the LLM now reads their refund pages and calls them clear, while the
  labels say ambiguous. `nike.com` gained a refund flag (probably run-to-run variation). `ikea.co.id` is still labelled
  missing Terms, while the rule now counts a "Privacy Policy" link whose address contains `terms-and-conditions`.
- **MCC accuracy** changed on several sites whose crawled text changed (hema.nl, herschel.com, matias.store); the
  changes are between neighbouring codes, as in section 13.
- **Sites still sent to review although the labels do not** rose from 26 to 28 (the two newly fetched sites). The main
  causes remain low LLM confidence (25) and inconclusive answers (18), not missing pages.

### 14.5 Against the reference levels

Every measure is at or above its Low level in `docs/llm_validation_plan.md` section 6 (Terms of Service recall 0.95
against 0.95, refund recall 0.80 against 0.80, refund accuracy at confidence ≥ 0.9 95% against 95%), so the change is
accepted and these results become the new Mid.

## 15. Labels That May Conflict With the Labelling Guide

Found while improving the Terms and contact rules and while checking the MCC mix-ups (December 2026). Each case was
reviewed by the team; the decisions are below.

**Contact information.** Decision: a help centre or customer-service page with a contact option counts as contact
information (`docs/labelling_guide.md` updated). The team corrected four labels from missing to present:

| Site | Label now | What the site shows |
|---|---|---|
| silvan.dk | present | "Kontakt os" ("Contact us") link |
| coop.dk | present | consumer-service email link |
| nemlig.com | present | phone number link |
| webstore.com.br | present | contact form |
| buscape.com.br | missing (kept) | only a press-office email ("Imprensa"), not the operator's contact |

The contact rule (`src/mris/rules/policy.py`) now also accepts a help-centre or customer-service link (English and
other languages, a `help.` / `support.` host, or a `/help` path); an FAQ link alone does not count. On the saved
101-site crawl, with the corrected labels, the missing-contact flag goes from precision 0.20 / recall 0.83
(tp 5, fp 20, fn 1) to **precision 0.31 / recall 0.67 (tp 4, fp 9, fn 2)**. The new miss is mercadolibre.com.ar,
labelled missing but showing an "Ayuda" help centre; buscape.com.br is still found through its press email. Most of
the remaining 9 false flags are pages behind JavaScript or bot protection (for example jewelosco, safeway, gymshark,
foodpanda), where the crawler gets no footer at all.

For the third evaluation's predictions (`data/eval_101_predictions_run3.csv`, made before the help-centre rule), the
corrected labels alone move contact precision 0.21 → 0.18 and recall 0.60 → 0.83 on the fetched sites; no other measure
changes.

**Industry (MCC)** (the guide: marketplaces with many independent sellers are "Online marketplace or mixed general
goods", 5399; a mixed catalog takes the category covering most products). Decision: the team **kept the existing
labels**, so these sites still count as MRIS errors:

| Site | Label | Note |
|---|---|---|
| peoria.craigslist.org, lazada.com.ph, shopgoodwill.com | 5311 Department and general merchandise | marketplace / classifieds / auctions: 5399 by the guide |
| capitaloneshopping.com, gatry.com | 5311 | price-comparison and deal sites that do not sell goods themselves |
| marktplaats.nl | 5945 Toys, hobbies and games | general classifieds marketplace |
| wayfair.ca | 5311 | mostly furniture and home furnishings (5712) |
| herschel.com | 5311 | bags and luggage (5948) |

Sites labelled 5311 are the largest single source of MCC errors: 10 of the 56 wrong codes in section 14 (MRIS chose
5399 for 4 of them and "Other or unclear" for 4). Since the labels stay as they are, the industry list in
`config/industries.yaml` is not reworded: a rewording that follows the guide would not raise the measured accuracy on
these sites, and it changes the LLM prompt, which needs a new evaluation.

## 16. Results by Industry: Third Evaluation

Section 9 used the first evaluation. This section repeats it for the third evaluation
(`data/eval_101_predictions_run3.csv`, 93 fetched sites) on the labels as corrected in section 15, and adds false
positives and negatives per industry. Produced by `python scripts/eval_report.py data/List_100SItes_ManualData.csv
data/eval_101_predictions_run3.csv` (`per_category`).

"Extra reviews" = sites the label approves but MRIS sends to review (routing false positives). "Missed" = sites the
label sends to review but MRIS approves (routing false negatives). Flag columns add up the five risk flags.

| Industry (label) | Sites | MCC correct | Label review | MRIS review | Missed | Extra reviews | Flag FP | Flag FN |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Clothing and accessories | 23 | 15 | 9 | 15 | 1 | 7 | 8 | 5 |
| Department and general merchandise | 12 | 2 | 8 | 12 | 0 | 4 | 11 | 7 |
| Consumer electronics and appliances | 10 | 6 | 5 | 10 | 0 | 5 | 10 | 2 |
| Grocery and food stores | 5 | 4 | 4 | 5 | 0 | 1 | 0 | 7 |
| Computers and software (retail) | 4 | 1 | 3 | 4 | 0 | 1 | 0 | 1 |
| Furniture and home furnishings | 4 | 2 | 2 | 4 | 0 | 2 | 1 | 1 |
| Toys, hobbies and games | 4 | 1 | 4 | 4 | 0 | 0 | 2 | 0 |
| Cosmetics and beauty products | 3 | 1 | 2 | 3 | 0 | 1 | 1 | 2 |
| Fast food and takeout | 3 | 0 | 2 | 3 | 0 | 1 | 3 | 2 |
| Home decor and housewares | 3 | 0 | 3 | 3 | 0 | 0 | 4 | 2 |
| Online marketplace or mixed general goods | 3 | 1 | 3 | 3 | 0 | 0 | 1 | 3 |
| Pet supplies | 3 | 2 | 2 | 2 | 0 | 0 | 0 | 0 |
| 11 industries with 1-2 sites | 16 | 2 | 9 | 15 | 0 | 6 | 18 | 6 |
| **All fetched sites** | **93** | **37** | **56** | **83** | **1** | **28** | **59** | **38** |

Where the errors come from:

- **Routing.** One risky site in 93 is approved (internationaljock.com, clothing, labelled for delayed delivery),
  which is the 1.8% false negative rate. The cost is on the other side: 28 of the 37 sites the labels approve are
  sent to review (automation 24%). Clothing (7) and electronics (5) contribute most of them, because they are the
  largest groups; the usual causes are missing contact information, ambiguous refund answers and low LLM confidence
  (section 5).
- **Industry codes.** Accuracy falls with group size. The four largest groups (50 sites) have 27 correct codes (54%);
  the 16 industries with 1-3 sites (31 sites) have 6 (19%). Department and general merchandise is still the weakest
  large group (2 of 12): the labels use 5311 for marketplaces and deal sites that MRIS calls 5399 or "Other", and the
  team kept these labels (section 15). Other repeated mix-ups are computer software against electronics
  (5734 / 5732, 3 sites), home decor against hardware (5719 / 5251, 2) and fast food against restaurants
  (5814 / 5812, 2).
- **False flags.** Department stores (11) and electronics (10) have the most. In both, refund (4 each) and missing
  contact (4 and 2) lead: large retailers often keep returns rules and contact options behind JavaScript help centres
  the crawler cannot read. The two gyms add 5 false flags between them.
- **Missed flags.** Delayed delivery is missed in almost every group (21 of 39 labelled cases; clothing and
  department stores 4 each). Grocery misses 3 of the 8 restricted-goods cases: alcohol or tobacco in a grocer's range
  that the model does not report.
- **Small groups.** 16 of the 23 industries have 3 sites or fewer, so per-industry rates are not reliable; they show
  where to look, not how good MRIS is for that industry. The planned 10,000-site run is needed for real
  per-industry figures.

## 17. Paid Tier and Repeated Runs (11 December 2026)

### 17.1 What changed

- **Provider account.** The same model (`openai/gpt-oss-20b`) was called through OpenRouter, a pay-as-you-go
  service, instead of Groq's free tier. Every request was sent to Groq (`config/llm_openrouter.yaml`:
  `provider.order` Groq first, no fallbacks), so only the account and its limits changed. Token pacing is off,
  because the paid tier has no per-minute token limit. Chosen with `MRIS_LLM_PROFILE=openrouter`.
- **Saved-page test** (`scripts/saved_page_test.py`). `crawl` fetches the sites once and saves the cleaned pages and
  rule results (no raw HTML) in `output/saved_pages/sites.jsonl`; running it again retries only the sites that
  failed. `run --runs 5 --name <test>` repeats only the LLM call and the routing on those saved pages, with the
  answer cache off, and reports every run, the mean and range, and the sites whose decision changed.

### 17.2 End-to-end run on the paid tier

One full run of the 101 sites (crawl, rules, LLM, routing), answer cache off, started 01:29 on 11 December.

| Measure | Result |
|---|---|
| Total time | 37.9 s; 100 sites finished within 30 s |
| Sites fetched | 86 (12 robots.txt unavailable, 3 blocked) |
| LLM calls | 83 (3 fetched sites had no readable text); 82 usable, 1 HTTP 400; median 0.69 s; 0 rate-limit refusals |
| Tokens | 164,667 |
| Missed risky sites (fetched) | 3 of 53 (5.7%) |
| Low-risk sites cleared (fetched) | 6 of 33 (18%) |
| Routing agreement (fetched) | 65.1% |
| MCC accuracy (fetched) | 43.0% |

On the 85 sites fetched both on 6 and 11 December, misses went from 1 to 3 (bushiroad-store.com and
marksandspencer.com became misses) and agreement from 68.2% to 64.7%. A single run cannot say whether the cause was
the LLM or changes on the sites, which is why the saved-page test was built.

### 17.3 Five runs on identical pages

The 101 sites were crawled once (retrying failed sites after 10 minutes); 98 could be saved: 54 labelled
HUMAN_REVIEW and 44 NO_HUMAN_REVIEW. wayfair.ca blocked the crawler, and wickes.co.uk and kmart.co.nz never served
robots.txt.

| Run (test `base`) | Missed (of 54) | Cleared (of 44) | Agreement | MCC | NAICS | Unusable answers | LLM time |
|---|---|---|---|---|---|---|---|
| 1 | 1 | 11 | 65.3% | 41.8% | 45.9% | 6 | 5.1 s |
| 2 | 1 | 13 | 67.3% | 42.9% | 45.9% | 7 | 4.3 s |
| 3 | 2 | 12 | 65.3% | 42.9% | 44.9% | 4 | 5.3 s |
| 4 | 2 | 11 | 64.3% | 43.9% | 46.9% | 4 | 4.0 s |
| 5 | 2 | 13 | 66.3% | 43.9% | 46.9% | 5 | 4.0 s |
| **Mean** | **1.6** | **12** | **65.7%** | **43.1%** | **46.1%** | **5.2** | **4.5 s** |

- **Stability:** 92.9% of sites had the same routing in all five runs, and 74.5% the same MCC.
- **Sites whose routing changed:** prettylittlething.com, sallybeauty.com, lookfantastic.com, dorothyperkins.com,
  us.shop.realmadrid.com, marksandspencer.com, us.boohoo.com. All are large fashion or beauty retailers whose
  answers sit near a threshold (for example a refund policy judged ambiguous in some runs and not in others).
- **Misses:** internationaljock.com in 5 of 5 runs (slow delivery not on the crawled pages) and
  marksandspencer.com in 3 of 5 (labelled for wine, which is not in the text the model receives).
- **Unusable answers** had two causes: 3 sites with no readable text in every run (goapotik.com, letgo.com,
  torpedo7.co.nz), and 1-4 sites per run whose call failed with HTTP 400 (shopdisney.co.uk, lifestraw.com,
  us.shop.realmadrid.com, gumtree.com). The errors had a known cause, so we could fix them.

### 17.4 Fixes and their effect

**Retry fix (test `fixes`).** The HTTP 400 message from the provider was "Failed to generate JSON" or "Failed to
validate JSON", with no reason given. Calling the four sites again showed that their answers needed 548-756 tokens,
more than the 600-token output limit; with 1,200 tokens all four answered with valid JSON. MRIS already doubles the
limit and retries when an answer is cut off, but recognised only Groq's own wording ("max completion tokens").
`src/mris/llm/client.py` now treats these messages as a cut-off answer too (test in `tests/test_llm_pacing.py`).

| Five runs, 98 sites | `base` | `fixes` |
|---|---|---|
| Missed (of 54) | 1.6 (1-2) | 2.2 (1-3) |
| Cleared (of 44) | 12 (11-13) | 11.8 (11-13) |
| Agreement | 65.7% | 64.9% |
| MCC / NAICS | 43.1% / 46.1% | 44.3% / 46.7% |
| Unusable answers | 5.2 (4-7) | 3 (3-3) |
| Same routing / MCC in all runs | 92.9% / 74.5% | 90.8% / 77.6% |

The fix removed every failed call; the three unusable answers left are the sites with no text. The recovered sites
mostly kept their routing: shopdisney.co.uk and gumtree.com still go to review, as labelled; lifestraw.com usually
goes to review because its industry is not recognised; us.shop.realmadrid.com was cleared in 3 of 5 runs. The
extra misses come from mineolafashion.com, cleared in 3 of 5 runs after the fix. Before, its refund policy was
judged ambiguous in all five runs; after, in two. Its calls never failed, so the fix does not touch them and this
looks like run-to-run variation, but it cannot be proved. The differences between the two columns are within the
range of a single test, so the fix is reported as removing failed answers, not as improving accuracy.

**JavaScript sites (test `js_fix`, one run).** The three sites without text send HTML that is 2-80 KB of scripts
and menus. The optional browser fallback (Playwright with Chromium, off by default) started only for pages under
500 bytes, so it never ran for them. Changes in `src/mris/scraper/`:

- The fallback starts when the home page has under 100 characters of readable text, whatever its size, and waits
  until the page finishes loading (up to 5 s) instead of a fixed 0.9 s.
- When the home page needed the browser, up to three policy pages without text are rendered too.
- A site that refuses the browser (HTTP 401 or 403) is reported as **blocked**; MRIS does not try to get around it.
- A site where no page has readable text is reported as **limited content** and is not sent to the LLM.
- A home page with under 200 characters of text starts with its title and meta description
  (`src/mris/processing/clean.py`), so the model still learns what the site sells.

With the fallback on, goapotik.com was classed as an online pharmacy (MCC 5912, a restricted category) and
torpedo7.co.nz showed that it no longer sells online; both went to review, as labelled. letgo.com refused the
browser ("Access Denied") and is now reported as blocked. One run on the 97 saved sites: 1 of 53 risky sites
missed, 12 of 44 low-risk sites cleared, agreement 66.0%, MCC 46.4%, NAICS 48.5%, no unusable answers.
Rendering is slow (torpedo7.co.nz took 65 s with four pages), so it stays off by default
(`MRIS_ENABLE_DYNAMIC_FALLBACK=1` turns it on). The title-and-description change applies only to sites crawled
after it, so the `base` and `fixes` tests used the same text. Tests: `tests/test_js_shell_sites.py`.

### 17.5 Findings

1. **The 60-second target is met on a paid tier:** 37.9 s for 101 sites.
2. **The LLM varies on identical input**, even at temperature 0: 7-9 of 98 sites changed routing over five runs.
   This is about the size of the differences between our evaluations, so single-run comparisons of one or two
   sites should not be read as improvements or regressions.
3. **Misses are concentrated:** internationaljock.com and marksandspencer.com account for most of them in every
   test, and both are crawler-coverage problems (delivery times and products the crawler does not reach), not
   model errors.
4. **Unusable answers are solved** for these sites: none in the last run, against 4-7 per run before.
5. **For 10,000 sites,** tokens (about 16 million) are no longer the limit. A list of 10,000 English
   shop sites has been prepared from Web Data Commons product data (Brinkmann et al., 2023, listed in the references of `final_report.md`); about 40% are Shopify
   shops, which share one request limit, so the run needs polite crawling over several hours, progress saving and
   resuming.

## 18. The 10,000-Site Run (11-12 December 2026)

### 18.1 Set-up

- **Sites:** the unlabelled list in `data/merchants_10000.csv` (section 17.5): English-language
  shops from the Web Data Commons product data, 4,000 on Shopify and 6,000 on other platforms, benchmark sites
  excluded.
- **Settings:** those of section 17: `openai/gpt-oss-20b` through OpenRouter with every request sent to Groq, answer
  cache off, browser fallback off. Two changes in generated settings files only (`output/run_10k/config_*.yaml`):
  one domain-age lookup at a time (instead of 8), and for Shopify parts one or two sites at a time (instead of 30).
- **Runner** (`scripts/run_10k.py`): splits the list into parts, runs each part through `assess_urls` in its own
  process and writes `results/<part>.csv` and a summary only when the part finishes. Running it again skips
  finished parts. It counts web requests and HTTP 429 refusals per part from httpx's log. For Shopify parts it
  stops the part when 5 different shops refuse within 60 s, waits 15 minutes (doubling to 60) and tries again.
  `report` combines the parts; a site in a retry part replaces its earlier row. The combined file is
  `output/run_10k/all_results.csv`.
- **Trial:** 200 sites (80 Shopify, 120 others) first. A part was stopped on purpose half-way: no partial results
  were written, and running the command again redid only that part.

### 18.2 What happened

| Stage | Result |
|---|---|
| Trial, 11 Dec 18:10 | 196 of 200 assessed; 0 refusals from merchant sites; rdap.org refused 91 domain-age lookups at 8 at a time |
| 6,000 other sites, 18:19-19:38 | 12 parts of 500 (the first 120 in the trial); 0.4-0.9 s per site; merchant refusals only from single shops |
| Shopify, 2 at a time, 19:38-20:13 | First 500 sites clean (2 refusals in about 4,900 requests). In the next part Shopify refused robots.txt for almost every shop from about site 350 on: 141 sites not crawled. Run stopped by hand |
| Shopify, 1 at a time, 12 Dec 11:06-15:03 | The 141 sites again (all assessed) and 2,920 new sites in parts of 100; about 4.5 s per site; 15 refusals from merchant sites in about 31,000 requests; the automatic stop never triggered |

### 18.3 Results

| Measure | All | Shopify | Others |
|---|---|---|---|
| Sites | 10,000 | 4,000 | 6,000 |
| Assessed (fetch status ok) | 9,754 (97.5%) | 3,985 (99.6%) | 5,769 (96.2%) |
| Sent to review | 84.8% | 77.7% | 89.6% |
| Processing time | 5.8 h | 4.5 h | 1.3 h |
| Web requests | 104,063 | | |
| Unusable LLM answers | 5 | | |

Not assessed: robots.txt unavailable 220, blocked 9, timeout 6, error 6, DNS error 3, limited content 2.

| On the 9,754 assessed sites | Share |
|---|---|
| Ambiguous or missing refund policy | 44.9% |
| Missing Terms of Service | 27.9% |
| Delayed delivery | 21.1% |
| Restricted goods | 5.1% |
| Missing contact information | 3.3% |
| Working checkout detected | 86.8% |
| At least one payment gateway | 80.9% |
| Business address found | 36.8% |
| Domain age known | 37% (19 sites younger than 180 days) |
| Industry "Other or unclear" | 12.6% |

Largest industries: clothing 2,167, other or unclear 1,228, home decor 638, jewellery and watches 592, furniture 561,
consumer electronics 471, cosmetics 422, grocery 373.

Causes named for the 8,267 reviewed sites (a site can have several): refund policy missing, ambiguous or uncertain
71%; delivery timeline low-confidence or inconclusive 62%; missing Terms of Service 33%; unknown industry 15%;
delivery timeline risk 13%; missing delivery information 12%; restricted goods 8%; missing contact information
4%. 2,135 reviewed sites (26%) had no risk flag: only uncertain answers or an unknown industry.

### 18.4 Findings

1. **MRIS works at this scale** on one laptop: 97.5% of 10,000 live sites assessed, 5 unusable answers.
2. **The review rate matches the benchmark.** 84.8% here against 84-88% in the ten repeated runs on the benchmark
   pages, with the same leading causes. Shopify shops go to review less often (77.7%) than others (89.6%): they
   are flagged less often for missing Terms of Service (22.0% against 32.1%) and for the refund policy (34.9%
   against 51.8%), and their industry is unknown less often (7.4% against 16.2%), probably because Shopify gives
   every shop standard policy pages.
3. **A quarter of reviews carry no risk flag.** These are the cheapest reviews to remove, through a lighter review
   queue or a second question to the model.
4. **Shopify's shared limit sets the pace.** Two sites at a time worked for about 850 sites and was then blocked;
   one at a time ran 3,061 sites without a block. Three quarters of the processing time went to Shopify shops.
5. **Domain age needs another source.** On 11 December rdap.org refused about 4,900 lookups even one at a time
   (none on 12 December, when sites also ran one at a time), so domain age is known for only 37% of sites. Asking each registry's own RDAP server would avoid this shared limit.
6. **No accuracy figures.** The sites are unlabelled; a random labelled sample is needed to say how many of the
   reviews are necessary.
