# RiskLens AI: Triaging Merchant Websites with Rules and One LLM Call

**Merchant Risk Intelligence System (MRIS)**. A capstone project for Helcim.

**Team RiskLens AI:** Hareesh Babu Mathi, Jasleen Kaur, Kanishkkasri Ganesh, Senthil Kumar Thimma Viswanathan,
Tanziyabanu Sarfaraj Pathan

**Source code:** https://github.com/senthilkumar-creator/MRIS_Demo

---

## Contents

- [In short](#in-short)
- [1. Business understanding](#1-business-understanding): problem, objectives, related work
- [2. Data understanding](#2-data-understanding): sources and the labelled benchmark
- [3. Data preparation](#3-data-preparation): crawling, cleaning and rules
- [4. Modelling](#4-modelling): model choice, triage framework, confidence, validation plan
- [5. Evaluation](#5-evaluation): routing, risk flags, industry, speed
- [6. Discussion](#6-discussion): interpretation and limitations
- [7. Deployment and implementation](#7-deployment-and-implementation)
- [8. Conclusion](#8-conclusion): summary, requirements and results, future work, final thoughts
- [References](#references)

---

## In short

Before a payment provider accepts a new merchant, an analyst opens the merchant's website and checks it: can
customers actually pay, what does the business sell, does the site have Terms of Service, a clear refund policy,
realistic delivery times and a way to contact the business, and does it sell anything restricted? It is careful work,
and it does not scale.

We built **MRIS**, a tool that does this first look automatically. It crawls the site, runs deterministic checks,
asks a large language model (LLM) the questions that need reading comprehension, and then sends the merchant either
to **HUMAN_REVIEW** or to **NO_HUMAN_REVIEW**, with the reasons.

On 101 merchant websites labelled by hand, the final version:

- sent only **1 of 56** risky sites to NO_HUMAN_REVIEW (false-negative rate **1.8%**, down from 3.6% in our first
  evaluation);
- cleared **24%** of the low-risk sites without review (up from 17.5%), so reviewers can skip about one in four;
- crawls, cleans and checks 101 live sites in **about 23 seconds** (down from 2-5 minutes).

A timed end-to-end run of all 101 sites took 15.5 minutes on a free API tier, far from 60 seconds, and industry
codes are right only about 40% of the time. Both are explained below.

This report follows the CRISP-DM phases (Chapman et al., 2000): business understanding, data understanding, data
preparation, modelling, evaluation and deployment.

---

## 1. Business understanding

### The problem

Helcim, a Canadian payment processor, reviews the websites of merchants that apply for payment processing. The
sponsor's requirements name the signals that matter:

- **Checkout:** does the site have a working way to pay, and which payment gateways does it use?
- **Industry:** which Merchant Category Code (MCC, ISO 18245) and NAICS code fit the business, and do the products
  on the site match that industry?
- **Five risk flags:** delayed delivery, restricted or prohibited goods, missing Terms of Service, an ambiguous
  refund policy, and missing contact information.
- **Business details:** domain age and the declared business address.

A careful review takes 10-15 minutes per site (the time our labelling guide allows for the same checks). The sponsor's
targets for an automated tool were **100 websites in 60 seconds** and a validation run over **10,000 websites**
across MCC categories.

### Objectives

1. Accept a list of URLs (API, command line or dashboard) and return structured JSON or CSV.
2. Detect checkout and payment gateways, classify the industry, and raise the five risk flags.
3. Give every LLM-based field a confidence score, and route each merchant with a documented decision tree.
4. Never let speed or automation come at the cost of missing risky merchants: **the false-negative rate is the
   priority metric**. Missing a risky merchant costs far more than an extra review.

MRIS is a triage tool. It does not approve merchants; it decides which ones a person must look at. NO_HUMAN_REVIEW
means only that the website check found nothing a person needs to look at; the rest of onboarding still decides
whether the merchant is accepted. In this report, "cleared without review" means routed to NO_HUMAN_REVIEW.

### Background and related work

Classifying websites from their content is an established problem. Qi and Davison (2009) survey the features and
algorithms used for web page classification, and work on malicious and phishing sites shows how well supervised
models do when large labelled sets exist (for example Sahingoz et al., 2019). Those approaches need thousands of
labelled examples per class. We had none at the start, and a merchant-risk label depends on reading policy text
("returns accepted at our discretion", "ships in 6-8 weeks"), not only on page structure or URLs.

Large language models can answer such questions with no task-specific training (Brown et al., 2020), and they are
increasingly used as automatic judges of text (Zheng et al., 2023). Two known weaknesses shaped our design: models
can state things that are not in their input (hallucination; Ji et al., 2023), and their stated confidence is often
poorly calibrated (Guo et al., 2017, for neural networks in general). MRIS differs from a plain "ask the LLM if this
site is risky" approach in three ways:

- **Rules first.** Anything a rule can settle (is there a Terms page, an email address, a known gateway script) is
  settled by code, not by the model.
- **The model extracts facts; the code decides.** The model must quote the page and report facts such as the
  return window in days. The code checks that the quote exists, applies fixed thresholds, and overrides the model
  when its verdict contradicts its own facts.
- **Confidence is earned, not reported.** The model's own confidence is lowered whenever its evidence cannot be
  checked, and any uncertain field sends the site to a person.

---

## 2. Data understanding

### Sources

- **Merchant websites**, fetched live. The crawler reads robots.txt (Koster et al., 2022) and does not crawl sites
  that forbid it or whose robots.txt cannot be read.
- **Reference tables** in `config/`: 62 industry categories with their MCC and NAICS codes, payment-gateway
  signatures, and restricted-goods keywords.
- **Domain registration data** (RDAP) for domain age.
- **A labelled benchmark** of 101 merchant websites, created by the team.

### The labelled benchmark

There was no existing labelled data, so we wrote a labelling guide with the same definitions MRIS uses and labelled
101 real merchant websites by hand. For each site a team member recorded the routing decision, the industry (MCC and
NAICS), whether products match the industry, and the five risk flags.

- **Routing:** 56 HUMAN_REVIEW, 45 NO_HUMAN_REVIEW.
- **Risk flags:** ambiguous refund policy 40, delayed delivery 39, missing Terms of Service 22, restricted goods 8,
  missing contact information 6.
- **Industries:** 24 different categories; clothing (23 sites), department and general merchandise (12) and
  consumer electronics (10) are the largest.
- **Geography:** 56 `.com` sites and sites from New Zealand, Denmark, Germany, Canada, Indonesia, Poland, Brazil,
  the Netherlands, Greece, the UK, the Philippines and others, in several languages.

Restricted goods (8 sites) and product mismatches (none) are thin, so results for them are indicative only.

### Labels need care too

When MRIS and a label disagreed, we checked the live site. Several labels contradicted our own guide; for example
sites with a "Kontakt os" (Contact us) link were labelled as missing contact information. The team reviewed each case:
four contact labels were corrected, and the rule "a help centre with a contact option counts as contact information"
was added to the guide. Industry labels that disagree with the guide (marketplaces labelled as department stores)
were kept, so those sites still count as MRIS errors.

---

## 3. Data preparation

Each website goes through the same steps (Figure 1).

![MRIS pipeline](figures/fig1_pipeline.png)
*Figure 1. The MRIS pipeline. Rules settle everything that can be checked directly; the LLM, called once per
site with all its questions together, handles only what needs reading the text.*

1. **URL checks.** Normalise the URL and refuse private network addresses (protection against requests to internal
   systems).
2. **Crawling.** Fetch the home page and up to five linked pages: Terms, refund, shipping, contact and checkout.
   Policy pages that the home page does not link are looked for one level deeper and on a few common paths such as
   `/terms` or `/contact-us`; a guessed page counts only if its title names the page type. Requests are capped in
   size, rate-limited per host and retried on failure.
3. **Cleaning.** Remove scripts, styles and hidden elements, keep the visible text, and select the passages about
   refunds, delivery, contact and products. At most 3,000 characters per site go to the LLM, which keeps each call
   at about 2,000 tokens.
4. **Rules.** Detect checkout buttons and payment-gateway signatures, Terms of Service and contact links (including
   other languages), restricted-goods keywords, the business address and the domain age.
5. **Missing values.** A page that cannot be fetched is not guessed: the site is sent to review with the reason.
   A question with no text to judge (for example no delivery text at all) is answered by a rule ("no delivery
   information found") instead of being sent to the model.

In machine-learning terms, steps 3 and 4 are the feature engineering: the model never sees raw HTML, only cleaned,
relevant passages and the rule results.

---

## 4. Modelling

### Model selection

We did not train a model, because 101 labelled sites are far too few to train a classifier for 62 industries and
five risk flags. Instead we used a pre-trained LLM, guided by a structured prompt, and spent our labelled data on
measuring and tuning the whole system.

We compared models on identical prompts with `scripts/llm_benchmark.py`:

- **`openai/gpt-oss-20b` on Groq** (OpenAI, 2025): 0.6-0.8 s per call, about 2,000 tokens per site. **Chosen.**
- `openai/gpt-oss-120b`: similar answers, 0.7-1.6 s per call.
- `qwen/qwen3.8-27b`: similar speed; answers differed on some sites.
- A local `llama3.1:8b` through Ollama: free and private, but much slower on a laptop CPU; 3-billion-parameter
  models were too inaccurate.

Settings: temperature 0, low reasoning effort, at most 600 output tokens, and **one call per site** for all LLM
questions together, because the free tier limits tokens per minute and per day.

### What the model is asked

One prompt asks for four things, each with a verdict, facts and a short quote from the page:

- **Industry:** the number of one of 62 categories (the code then looks up MCC and NAICS; the model never writes
  codes), a second category for mixed catalogues, and 2-4 product words from the page.
- **Refund policy:** the return window in days, whether a return process is described, and conditions such as
  "store credit only".
- **Delivery:** the longest stated delivery time and whether pre-orders have dates.
- **Restricted goods:** which restricted categories are sold, confirming or rejecting the keyword matches the rules
  found.

### Triage framework

The decision engine (`src/mris/decision/`) uses **OR logic**: any one trigger sends the merchant to review.

- The site could not be fetched, or the LLM answer is unusable.
- A risk flag is raised: missing Terms of Service, missing contact information, no or an ambiguous refund policy,
  delivery over 14 days or undated pre-orders, restricted goods, or missing delivery information for physical goods.
- The industry is high-risk, unknown, or does not match the products.
- An LLM answer is inconclusive, or any LLM field has a confidence below **0.70**.
- The domain is younger than 180 days.

Only a site with none of these goes to NO_HUMAN_REVIEW. Every trigger is written into `review_reasons`, with the
evidence quote where there is one, so a reviewer sees why the site was sent to them.

### Confidence scoring and checks on every answer

The model reports a confidence of 0.9-1.0 for almost everything, so its own number cannot separate good answers
from bad ones. MRIS starts from it and lowers it when something can be checked and fails:

- the quoted evidence is not in the text the model was given: capped at 0.5;
- the verdict contradicts the facts the model itself extracted (for example a 30-day window and a clear process,
  but "ambiguous"): the facts decide, and the confidence is capped at 0.5;
- the rules disagree with the model (a return window the model missed, restricted keywords it did not confirm):
  capped at 0.5;
- no quote, or refund or delivery judged without the matching policy page: multiplied by 0.85.

Because 0.5 is below the 0.70 threshold, every unverified answer goes to a person.

### Validation plan

The full plan is in `docs/llm_validation_plan.md`. It has four layers:

1. **Automated tests** on every change, without the model (294 tests).
2. **Checks on every answer** at run time (above).
3. **Evaluation against the hand labels** after any change to the prompt, model, crawler or settings, using the
   metrics below.
4. **Before/after comparison** on the same sites, accepted only if no measure drops below its reference level.

The metrics are the **false-negative rate** (risky sites sent to NO_HUMAN_REVIEW; priority), the **automation rate** (low-risk sites
sent to NO_HUMAN_REVIEW), routing agreement, precision and recall per risk flag, exact MCC and NAICS accuracy, accuracy among
answers with confidence of at least 0.9, and the Brier score (Brier, 1950) for confidence.

**Training and validation split.** There is no training step. All 101 sites were used for tuning and for the reported
figures, so the figures are likely somewhat optimistic for new sites. When we tested whether a different confidence
threshold would help, we split the sites into a tuning part (63) and a check part (32). A separate test set and a
second labeller were planned but were out of scope.

---

## 5. Evaluation

We evaluated the system three times on the same labelled sites. Evaluation 1 is the **baseline**: the first complete
version. Between evaluations we changed one thing at a time and re-measured.

- **Evaluation 2, detection fixes:** delivery risk raised only from facts, restricted-goods confidence redefined as
  certainty, unknown industries sent to review, and provider daily limits handled cleanly.
- **Evaluation 3, policy-page discovery:** the crawler finds refund, shipping, Terms and contact pages that the home
  page does not link.

![Three evaluations](figures/fig2_evaluations.png)
*Figure 2. Routing results of the three evaluations (fetched sites only).*

**Why automation and agreement dipped slightly in evaluation 3.** From evaluation 2 to evaluation 3 the automation
rate fell from 25.7% to 24.3% and routing agreement from 70% to 69%. This is not a change in how MRIS routes: on the
91 sites fetched in both evaluations, the false-negative rate, automation rate and agreement are identical. The
difference comes from two sites that were fetched for the first time (lazada.com.ph and overstock.com, whose
robots.txt could not be read before). Both are labelled NO_HUMAN_REVIEW, and MRIS sends both to review, so the
number of low-risk sites grew from 35 to 37 while the number cleared stayed at 9. Both measures remain well above
the baseline (17.5% and 63%).

### Routing

![Routing matrix](figures/fig4_routing.png)
*Figure 3. Routing in the third evaluation compared with the reviewers' labels.*

- **Missed risky sites:** 1 of 56 (1.8%). The one miss, internationaljock.com, has slow delivery times that are not
  on any page the crawler reached.
- **Automation:** 9 of 37 low-risk sites sent to NO_HUMAN_REVIEW (24%). Compared with today's process, where every
  site is reviewed (0% automation), reviewers can skip about a quarter of low-risk merchants.
- **Extra reviews:** 28 low-risk sites still go to review. In the first evaluation the main causes were false refund
  and delivery flags and missing policy pages; after the fixes, the main causes are low LLM confidence (25 sites)
  and inconclusive answers (18).

**Is the threshold the problem?** We re-routed the saved results under 40 combinations of thresholds without new
LLM calls. The best setting that keeps misses low cut reviews only from 90.5% to about 84% and raised the
false-negative rate from 3.6% to 5.5%. Ignoring uncertain answers entirely cut reviews to 61%, but missed about one
risky site in five. We kept 0.70: the extra reviews come from the detection, not from the threshold.

### Risk flags

![Risk flags](figures/fig3_risk_flags.png)
*Figure 4. Recall and precision for the five risk flags.*

- **Missing Terms of Service** (rule): recall 0.95, precision 0.70. Most false flags are sites whose pages are
  loaded by JavaScript or blocked for bots, so the crawler sees no footer.
- **Ambiguous refund policy** (LLM): recall 0.80, precision 0.67, up from 0.58 at baseline once the crawler reached
  the actual refund pages.
- **Delayed delivery** (LLM): precision rose from 0.44 to 0.69 once the flag had to be backed by facts, but recall is
  0.46; slow delivery is often stated only in the checkout or product pages.
- **Missing contact information** (rule): precision 0.31. Help centres and contact links in other languages now
  count, but bot-protected sites still look empty.
- **Restricted goods** (hybrid): recall 0.13 on 8 labelled sites. Alcohol or tobacco inside a grocer's range is
  rarely in the text the model receives.

### Industry classification

- Exact MCC accuracy is **40%** (NAICS 44%). Accuracy is 54% in the four largest industries and 19% in industries
  with 1-3 sites.
- Most errors are neighbouring codes: department store against general merchandise (5311 / 5399), computers against
  electronics (5734 / 5732), fast food against restaurants (5814 / 5812).
- Industry confidence is not reliable: answers with confidence 0.9 or more are right only 50% of the time. For the
  other fields, high-confidence answers are right 89-100% of the time.

### Speed

![Crawl speed](figures/fig5_crawl_speed.png)
*Figure 5. Crawl, cleaning and rules for 101 live sites before and after moving HTML parsing to worker processes.*

- **Crawl, cleaning and rules:** profiling showed the crawler was using one CPU core at 100% for HTML parsing, which
  stalled network connections and caused timeouts. Moving parsing to worker processes and using a faster parser cut
  parsing CPU time by about three quarters. 101 sites now take **about 23 seconds** with 30 sites at once:
  **the 60-second target is met for this part.**
- **LLM step:** each call takes 0.6-0.8 s, but Groq's free tier allows only 8,000 tokens per minute and 200,000 per
  day, so the token budget, not the model, sets the pace. With a tier of about 200,000 tokens per minute the estimate
  is about 40 seconds for 100 sites, but we have not measured it.
- **End-to-end benchmark:** on 6 December 2026 we timed one full run of the 101 labelled sites (crawl, rules, one LLM
  call per site and routing) with the settings in `config/config.yaml`, the answer cache off, on the Groq free tier.

  | Measure | Result |
  |---|---|
  | Total time, 101 sites | **927 s (15.5 minutes)**, about 9.2 s per site |
  | Sites fetched and assessed | 100 of 101 (console5.com blocked) |
  | Rate-limit or provider failures | 0; 4 answers failed the format checks and went to review |
  | Missed risky sites | 1 of 55 (1.8%), again internationaljock.com |
  | Low-risk sites cleared without review | 12 of 45 (26.7%) |
  | Routing agreement | 66% |

  The full pipeline is about 15 times slower than the 60-second target on the free tier. Almost all of the time is
  waiting for the token budget: crawling, cleaning and rules alone take about 23 seconds. The accuracy figures are
  close to the third evaluation. Eight sites that could not be fetched then were fetched this time, all labelled
  NO_HUMAN_REVIEW; MRIS cleared four and sent four to review. The rest of the difference in agreement (66% against
  69%) is run-to-run variation in live pages and LLM answers, which is why repeated runs are listed as future work.
- **10,000 sites** need about 20 million tokens, roughly 100 days on the free tier. This run was not possible within
  the project.

---

## 6. Discussion

**MRIS is safe but cautious.** It almost never clears a risky merchant without review, which is what the sponsor asked for, but
it still sends three quarters of the low-risk merchants to a person. Every one of those comes with written reasons,
so the review itself is faster, but the workload saving is smaller than we hoped.

**Most errors come from what the crawler can see.** The one missed site, most false Terms and contact flags and the
missed delivery and restricted-goods cases all trace back to text the crawler did not reach: pages built by
JavaScript, bot protection, or information that sits only in checkout. Policy-page discovery helped the refund and
delivery flags more than any prompt change did.

**Making the model show its evidence paid off.** Requiring facts and quotes turned delivery flags from mostly wrong
(precision 0.44) to mostly right (0.69), and redefining one confidence field reduced low-confidence answers for
restricted goods from 54 to 5. The checks cannot catch a model that misreads a page consistently, but they catch
invented evidence.

**Labels are part of the measurement.** Some disagreements were label errors, and some labels follow a different
reading of the industry list than our guide. With one labeller per site and no second opinion, part of the measured
error is label noise.

### Limitations

- **One labelled set of 101 sites**, used for both tuning and measurement; figures are likely optimistic, and rare
  cases (restricted goods, product mismatches) have very few examples.
- **No measurement of run-to-run stability.** The LLM can answer differently on repeated runs; three repeated runs
  were planned but needed more token budget than the free tier allows.
- **No 10,000-site run**, and only one timed end-to-end run, on the free tier; a paid tier was not measured.
- **JavaScript-heavy and bot-protected sites** are only partly covered; browser rendering exists but is off by
  default.
- **Confidence is not calibrated.** The scores rank answers by trust, but are not probabilities, because a calibration
  would need a second labelled set.
- **A prototype:** no user accounts or production hardening; the dashboard and API are meant to run locally.

---

## 7. Deployment and implementation

- **Interfaces:** a FastAPI service with `/assess` (risk triage) and `/scrape` (crawler only), a browser dashboard,
  and a command-line tool. Input is a list of URLs or a CSV; output is JSON or CSV with one row per site.

  ![Dashboard](figures/fig6_dashboard.png)
  *Figure 6. The dashboard after a live run on three merchant sites (19 s): two are cleared without review, and
  bang-olufsen.com goes to HUMAN_REVIEW with its flag and three written reasons, including the quoted evidence.*
- **Tools:** Python, FastAPI, httpx, BeautifulSoup with lxml, pandas, pydantic and YAML configuration, Groq's
  OpenAI-compatible API, pytest, and GitHub for version control and pull-request reviews.
- **Code structure** (`src/mris/`): `scraper/` (crawler and parser), `processing/` (cleaning), `rules/` (checkout,
  gateways, policies, location, restricted keywords), `llm/` (prompt, client with token pacing and answer cache,
  checks, confidence), `decision/` (routing), `eval/` (metrics) and `api.py`. All thresholds are in
  `config/config.yaml`, so they can be changed without code changes.
- **Challenges:** bot protection and robots.txt rules; the provider's rate limits (in our first run 24 of 101 sites
  failed until we added token pacing and daily-limit handling); a crawler that was CPU-bound on one core; an LLM
  whose confidence was always high; and labels that needed a second look.

---

## 8. Conclusion

### Summary

MRIS turns a merchant website into a structured risk assessment in seconds of crawl time and one LLM call. On 101
hand-labelled sites it misses 1 of 56 risky merchants and clears about a quarter of the low-risk ones without
review, with a written reason for every review. Its design (rules first, facts and quotes from the model, decisions
in code) makes every automated answer checkable.

### Requirements and results

| Sponsor requirement | Result | Status |
|---|---|---|
| Accept a list of URLs; return JSON or CSV | API, command line and dashboard; JSON and CSV output | Met |
| Route each merchant with reasons | HUMAN_REVIEW / NO_HUMAN_REVIEW from a documented decision tree, with written reasons and confidence | Met |
| Few risky merchants missed (priority) | 1 of 56 (false-negative rate 1.8%) | Met |
| Reduce manual reviews | 24% of low-risk sites cleared without review | Partly met |
| Five risk flags | Terms recall 0.95, refund 0.80, contact 0.67, delivery 0.46, restricted goods 0.13 | Partly met |
| MCC and NAICS codes | 40% and 44% exact | Partly met |
| Checkout, gateways, domain age, address | Detected by rules; not measured against labels | Built, not measured |
| 100 websites in 60 seconds | Crawl, cleaning and rules: 23 s. Full pipeline with the LLM, measured: 927 s on the free tier | Not met (crawl part met) |
| Validation over 10,000 websites | Not run; needs about 20 million LLM tokens | Not met |

### Future work

1. **Better coverage of pages:** enable browser rendering for JavaScript sites, and read checkout and product pages
   for delivery times and restricted goods.
2. **Fewer uncertain answers:** most extra reviews now come from low-confidence or inconclusive LLM answers.
3. **A second labelled set and a second labeller**, to measure accuracy without tuning bias and to calibrate
   confidence.
4. **Repeated runs and the 10,000-site run** on a paid tier or another provider, including the per-industry
   analysis that 101 sites cannot support.
5. **Clearer industry definitions** for neighbouring codes, agreed with the sponsor and checked against the labels.

### Final thoughts

The most useful lesson was that an LLM is most valuable when it is not trusted blindly. Rules settled most
questions; the model handled language; and the code checked the model. Measuring every change against hand labels
told us which ideas worked, and checking the labels taught us as much as checking the model.

---

## References

Brier, G. W. (1950). Verification of forecasts expressed in terms of probability. *Monthly Weather Review, 78*(1),
1-3.

Brown, T., Mann, B., Ryder, N., Subbiah, M., Kaplan, J. D., Dhariwal, P., Neelakantan, A., Shyam, P., Sastry, G.,
Askell, A., Agarwal, S., Herbert-Voss, A., Krueger, G., Henighan, T., Child, R., Ramesh, A., Ziegler, D., Wu, J.,
Winter, C., ... Amodei, D. (2020). Language models are few-shot learners. *Advances in Neural Information Processing
Systems, 33*, 1877-1901.

Chapman, P., Clinton, J., Kerber, R., Khabaza, T., Reinartz, T., Shearer, C., & Wirth, R. (2000). *CRISP-DM 1.0:
Step-by-step data mining guide*. SPSS.

Guo, C., Pleiss, G., Sun, Y., & Weinberger, K. Q. (2017). On calibration of modern neural networks. *Proceedings of
the 34th International Conference on Machine Learning, PMLR 70*, 1321-1330.

International Organization for Standardization. (2023). *Retail financial services: Merchant category codes* (ISO
Standard No. 18245:2023).

Ji, Z., Lee, N., Frieske, R., Yu, T., Su, D., Xu, Y., Ishii, E., Bang, Y. J., Madotto, A., & Fung, P. (2023). Survey
of hallucination in natural language generation. *ACM Computing Surveys, 55*(12), Article 248.

Koster, M., Illyes, G., Zeller, H., & Sassman, L. (2022). *Robots exclusion protocol* (RFC 9309). Internet
Engineering Task Force.

Office of Management and Budget. (2022). *North American Industry Classification System: United States, 2022*.
Executive Office of the President.

OpenAI. (2025). *gpt-oss-120b & gpt-oss-20b model card* (arXiv:2508.10925). arXiv.

Qi, X., & Davison, B. D. (2009). Web page classification: Features and algorithms. *ACM Computing Surveys, 41*(2),
Article 12.

Sahingoz, O. K., Buber, E., Demir, O., & Diri, B. (2019). Machine learning based phishing detection from URLs.
*Expert Systems with Applications, 117*, 345-357.

Zheng, L., Chiang, W.-L., Sheng, Y., Zhuang, S., Wu, Z., Zhuang, Y., Lin, Z., Li, Z., Li, D., Xing, E. P., Zhang, H.,
Gonzalez, J. E., & Stoica, I. (2023). Judging LLM-as-a-judge with MT-Bench and Chatbot Arena. *Advances in Neural
Information Processing Systems, 36*.

---

*Detailed documentation in the repository: `docs/evaluation_report.md` (all evaluation figures),
`docs/triage_decision_engine.md` (routing rules), `docs/llm_validation_plan.md` (validation plan),
`docs/llm_detection_layer.md` (LLM design), `docs/performance_testing.md` (speed) and `docs/labelling_guide.md`
(labels).*
