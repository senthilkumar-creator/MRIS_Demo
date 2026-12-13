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
- [4. Modelling](#4-modelling): model choice, triage framework, confidence, validation
- [5. Evaluation](#5-evaluation): routing, risk flags, industry, speed, repeated runs, the 10,000-site run
- [6. Discussion](#6-discussion): interpretation and limitations
- [7. Deployment and implementation](#7-deployment-and-implementation)
- [8. Conclusion](#8-conclusion): requirements and results, future work
- [References](#references)

The full figures behind every result are in `docs/evaluation_report.md`; section numbers below refer to it.

---

## In short

Before a payment provider accepts a new merchant, an analyst opens the merchant's website and checks it: can
customers pay, what does the business sell, are there Terms of Service, a clear refund policy, realistic delivery
times and a way to contact the business, and does it sell anything restricted? It is careful work, and it does not
scale.

**MRIS** does this first look automatically. It crawls the site, runs deterministic checks, asks a large language
model (LLM) the questions that need reading, and sends the merchant to **HUMAN_REVIEW** or **NO_HUMAN_REVIEW**, with
the reasons. On 101 merchant websites labelled by hand, the final version:

- sent only **1 of 56** risky sites to NO_HUMAN_REVIEW (false-negative rate **1.8%**, down from 3.6%);
- cleared **24%** of the low-risk sites without review (up from 17.5%);
- assessed all 101 sites end to end in **38 seconds** on a paid API tier, meeting the 60-second target;
- gave the same routing for 91-93% of sites over repeated runs on identical pages.

A run over **10,000 unlabelled shop sites** assessed 97.5% of them in 5.8 hours, with the same pattern of decisions.
Industry codes are right only about 40-46% of the time.

The report follows the CRISP-DM phases (Chapman et al., 2000).

---

## 1. Business understanding

### The problem

Helcim, a Canadian payment processor, reviews the websites of merchants that apply for payment processing. The
sponsor's requirements name the signals that matter:

- **Checkout:** a working way to pay, and which payment gateways the site uses.
- **Industry:** the Merchant Category Code (MCC, ISO 18245) and NAICS code, and whether the products match.
- **Five risk flags:** delayed delivery, restricted goods, missing Terms of Service, an ambiguous refund policy and
  missing contact information.
- **Business details:** domain age and business address.

A careful review takes 10-15 minutes per site. The targets for an automated tool were **100 websites in 60 seconds**
and a validation run over **10,000 websites**.

### Objectives

1. Accept a list of URLs (API, command line or dashboard) and return JSON or CSV.
2. Detect checkout and gateways, classify the industry and raise the five risk flags.
3. Give every LLM-based field a confidence score and route each merchant with a documented decision tree.
4. Never trade safety for speed: **the false-negative rate is the priority metric**, because missing a risky
   merchant costs far more than an extra review.

MRIS is a triage tool. It does not approve merchants; NO_HUMAN_REVIEW means only that the website check found
nothing a person needs to look at.

### Related work

Web page classification is well studied (Qi & Davison, 2009), and supervised models detect phishing sites well when
large labelled sets exist (Sahingoz et al., 2019). We had no labels, and merchant risk depends on reading policy text
("returns at our discretion", "ships in 6-8 weeks"). LLMs can answer such questions without training (Brown et al.,
2020) and are used as judges of text (Zheng et al., 2023), but they can state things not in their input (Ji et al.,
2023) and their confidence is poorly calibrated (Guo et al., 2017). MRIS therefore differs from "ask the LLM if this
site is risky" in three ways:

- **Rules first:** anything code can settle (a Terms page, an email address, a gateway script) is settled by code.
- **The model extracts facts; the code decides:** the model quotes the page and reports facts such as the return
  window; the code checks the quote, applies fixed thresholds and overrides verdicts that contradict the facts.
- **Confidence is earned:** it is lowered when evidence cannot be checked, and any uncertain field goes to a person.

---

## 2. Data understanding

- **Merchant websites**, fetched live. The crawler respects robots.txt (Koster et al., 2022).
- **Reference tables** in `config/`: 62 industry categories with MCC and NAICS codes, gateway signatures and
  restricted-goods keywords.
- **Domain registration data** (RDAP) for domain age.
- **A labelled benchmark** of 101 merchant websites, labelled by the team with a written guide: 56 HUMAN_REVIEW and
  45 NO_HUMAN_REVIEW; 24 industries; sites from more than 12 countries in several languages. Flags: ambiguous refund
  40, delayed delivery 39, missing Terms 22, restricted goods 8, missing contact 6. Results for restricted goods are
  indicative only.
- **10,000 unlabelled English-language shop sites** for the scale test, drawn from the Web Data Commons product data
  of the October 2024 Common Crawl (Brinkmann et al., 2023); each was checked to be online, a shop and in English,
  Shopify shops were capped at 40%, and benchmark sites were excluded.

**Labels need care too.** Where MRIS and a label disagreed, we checked the live site. Four contact labels
contradicted the guide and were corrected, and the guide now counts a help centre with a contact option as contact
information. Industry labels that disagree with the guide were kept, so they still count as MRIS errors.

---

## 3. Data preparation

![MRIS pipeline](figures/fig1_pipeline.png)
*Figure 1. The MRIS pipeline. Rules settle everything that can be checked directly; the LLM, called once per
site, handles only what needs reading the text.*

1. **URL checks:** normalise the URL and refuse private network addresses.
2. **Crawling:** the home page and up to five linked pages (Terms, refund, shipping, contact, checkout). Unlinked
   policy pages are looked for one level deeper and on common paths such as `/terms`. Requests are size-capped,
   rate-limited per host and retried.
3. **Cleaning:** keep the visible text and select passages about refunds, delivery, contact and products; at most
   3,000 characters (about 2,000 tokens) go to the LLM. Pages with almost no text get their title and description.
4. **Rules:** checkout buttons, gateway signatures, Terms and contact links (also in other languages),
   restricted-goods keywords, business address and domain age.
5. **Missing values:** a page that cannot be fetched is not guessed; the site goes to review with the reason. A
   question with no text to judge is answered by a rule, not the model.

Steps 3 and 4 are the feature engineering: the model never sees raw HTML.

---

## 4. Modelling

### Model selection

101 labelled sites are far too few to train a classifier for 62 industries and five flags, so we used a pre-trained
LLM with a structured prompt and spent the labels on measurement. Comparing models on identical prompts, we chose
**`openai/gpt-oss-20b` on Groq** (OpenAI, 2025): 0.6-0.8 s per call, with answers as good as the larger
`gpt-oss-120b`; a local `llama3.1:8b` was much slower. Settings: temperature 0, at most 600 output tokens and **one
call per site** for all questions together.

The prompt asks for the **industry** (one of 62 numbered categories; the code looks up MCC and NAICS), the **refund
policy** (return window, process, conditions), **delivery** (longest stated time, dated pre-orders) and **restricted
goods** (confirming or rejecting keyword matches), each with a verdict, facts and a quote.

### Triage framework

The decision engine uses **OR logic**: any one trigger sends the merchant to review.

- The site could not be fetched, or the LLM answer is unusable.
- A risk flag: missing Terms or contact information, no or an ambiguous refund policy, delivery over 14 days or
  undated pre-orders, restricted goods, or no delivery information for physical goods.
- The industry is high-risk, unknown or does not match the products.
- An answer is inconclusive, or any LLM field has confidence below **0.70**.
- The domain is younger than 180 days.

Every trigger is written into `review_reasons`, with the evidence quote, so reviewers see why a site was sent.

### Confidence and checks

The model reports 0.9-1.0 for almost everything, so MRIS lowers its confidence when a check fails: a quote not in the
text, a verdict that contradicts the model's own facts, or rules that disagree are capped at 0.5; a missing quote or
missing policy page multiplies it by 0.85. Because 0.5 is below 0.70, every unverified answer goes to a person.

### Validation

The plan (`docs/llm_validation_plan.md`) has four layers: 320 automated tests on every change; checks on every answer;
evaluation against the labels after any change; and before/after comparisons on the same sites. The metrics are the
**false-negative rate** (priority), the **automation rate** (low-risk sites cleared), routing agreement, precision
and recall per flag, exact MCC and NAICS accuracy, and the Brier score (Brier, 1950). There is no training step; all
101 sites were used for tuning and measurement, so the figures are likely somewhat optimistic.

---

## 5. Evaluation

We evaluated three times on the labelled sites, changing one thing at a time: the **baseline**; **detection fixes**
(delivery risk only from facts, unknown industries to review, clean handling of provider limits); and
**policy-page discovery** (finding refund, shipping, Terms and contact pages the home page does not link).

![Three evaluations](figures/fig2_evaluations.png)
*Figure 2. Left: routing results of the three evaluations (fetched sites only) and the mean of ten repeated runs on
identical saved pages, with a line from the lowest to the highest run. Right: share of assessed sites sent to review
in those runs and in the 10,000-site run, which has no labels, so its error rates cannot be measured.*

The small dip from evaluation 2 to 3 is not a routing change: on the 91 sites fetched in both, all three measures are
identical. Two newly fetched low-risk sites went to review (section 14).

### Routing

![Routing matrix](figures/fig4_routing.png)
*Figure 3. Routing in the third evaluation compared with the reviewers' labels.*

- **Missed risky sites:** 1 of 56 (1.8%). internationaljock.com states slow delivery only on pages the crawler does
  not reach.
- **Automation:** 9 of 37 low-risk sites cleared (24%), against 0% today, where every site is reviewed.
- **Extra reviews:** 28 low-risk sites still go to review, now mainly for low LLM confidence (25) and inconclusive
  answers (18). Re-routing under 40 threshold combinations cut reviews only from 90.5% to about 84% while raising
  misses, so we kept 0.70: the extra reviews come from detection, not the threshold (`triage_decision_engine.md` section 6.1).

### Risk flags and industry

![Risk flags](figures/fig3_risk_flags.png)
*Figure 4. Recall and precision for the five risk flags.*

- **Missing Terms** (rule): recall 0.95, precision 0.70; false flags are mostly JavaScript or bot-protected sites.
- **Ambiguous refund policy** (LLM): recall 0.80, precision 0.67.
- **Delayed delivery** (LLM): precision rose from 0.44 to 0.69 once flags needed facts; recall 0.46, because slow
  delivery is often stated only at checkout.
- **Missing contact** (rule): precision 0.31; bot-protected sites look empty.
- **Restricted goods** (hybrid): recall 0.13 on 8 sites; alcohol inside a grocer's range is rarely in the text.
- **Industry:** exact MCC 40%, NAICS 44%; most errors are neighbouring codes (department store against general
  merchandise, computers against electronics). Industry confidence is unreliable (high-confidence answers right 50%
  of the time), unlike the other fields (89-100%).

### Speed

![Crawl and end-to-end speed](figures/fig5_crawl_speed.png)
*Figure 5. Left: crawl, cleaning and rules for 101 live sites before and after moving HTML parsing to worker
processes. Right: the full pipeline with the LLM for the same sites on the paid and the free tier, against the
60-second target (the free-tier bar is cut).*

- **Crawl, cleaning and rules:** moving HTML parsing to worker processes cut 101 sites to **about 23 seconds**.
- **End to end on the free tier:** 927 s (15.5 minutes) for 101 sites; almost all of it waiting for the provider's
  token limit. 1 of 55 risky sites missed, 26.7% of low-risk sites cleared.
- **End to end on a paid tier** (same model and provider, through OpenRouter): **37.9 s**. 86 sites could be fetched
  that night; 3 of 53 risky sites missed, 18% cleared, agreement 65%. **The 60-second target is met** (section 17).

### Repeated runs

To separate LLM variation from changes on live sites, we saved the cleaned pages of 98 sites and repeated only the LLM
call and routing ten times (section 17).

- **The LLM is not fully repeatable, even at temperature 0.** 91-93% of sites kept the same routing; 7-9 borderline
  fashion and beauty retailers changed. Runs missed 1-3 of 54 risky sites and cleared 25-30% of low-risk ones, a
  spread as large as the differences between our evaluations.
- **Two fixes came out of this test.** Answers cut off by the output limit (reported only as "HTTP 400") are now
  retried with a larger limit, and pages built by JavaScript are rendered in a browser when they have almost no
  text. A run after both fixes had no unusable answers. Browser rendering stays off by default because it can take
  up to a minute per site.

### The 10,000-site run

On 11-12 December 2026 we ran MRIS over the 10,000 unlabelled shop sites with the benchmark settings. A small script
(`scripts/run_10k.py`) ran the list in parts and saved each part, so a stopped run could resume. Shopify shops share
one request limit across all stores: at two at a time Shopify blocked us after about 850 sites, so the rest ran one at
a time, and the 141 affected sites were run again (section 18).

| Measure | All sites | Shopify | Others |
|---|---|---|---|
| Sites | 10,000 | 4,000 | 6,000 |
| Assessed | **9,754 (97.5%)** | 3,985 (99.6%) | 5,769 (96.2%) |
| Sent to review (of assessed) | **84.8%** | 77.7% | 89.6% |
| Processing time | **5.8 hours** | 4.5 hours | 1.3 hours |

- **Not assessed:** 246 sites, mostly because robots.txt could not be read (220). Only 5 answers were unusable.
- **Review rate and reasons match the benchmark** (84-88% in the repeated runs): uncertainty about the refund policy
  (71% of reviewed sites) and delivery (62%), missing Terms (33%) and unknown industry (15%). **A quarter of reviewed
  sites had no risk flag**; only an uncertain answer or unknown industry sent them to review.
- **Other checks:** checkout found on 86.8% of sites and a payment gateway on 80.9%. Domain age was known for only
  37%, because the free lookup service refused most requests.

The sites have no labels, so this run shows scale and coverage, **not accuracy**.

---

## 6. Discussion

**MRIS is safe but cautious.** It almost never clears a risky merchant, as the sponsor asked, but sends three
quarters of low-risk merchants to a person, each with written reasons.

**Most errors come from what the crawler can see.** The missed site, most false Terms and contact flags and the
missed delivery and restricted-goods cases trace back to JavaScript pages, bot protection or text that sits only at
checkout. Finding policy pages helped more than any prompt change.

**Making the model show its evidence paid off.** Requiring facts and quotes raised delivery precision from 0.44 to
0.69. The checks cannot catch a consistent misreading, but they catch invented evidence.

**Single runs differ by about as much as our changes did,** so a change should be judged on several runs over saved
pages, not on one live run.

**Many reviews are about uncertainty, not risk.** A lighter queue or a second question to the model for the quarter
of reviewed sites with no risk flag is the most direct way to reduce reviews.

**Speed depends on the API tier; at scale, on polite crawling.** The same code took 15.5 minutes on the free tier and
38 seconds on a paid one; in the 10,000-site run most of the time went to Shopify shops crawled one at a time.

### Limitations

- **One labelled set of 101 sites,** used for tuning and measurement, with one labeller per site; figures are likely
  optimistic and rare cases have few examples.
- **The 10,000-site run has no labels,** and needed a separate script; MRIS itself cannot yet resume a stopped batch.
- **JavaScript-heavy and bot-protected sites** are only partly covered; browser rendering is slow and off by default.
- **Confidence is not calibrated;** that would need a second labelled set.
- **A prototype:** no user accounts or production hardening.

---

## 7. Deployment and implementation

- **Interfaces:** a FastAPI service (`/assess`, `/scrape`), a browser dashboard and a command-line tool; input is a
  list of URLs or a CSV, output JSON or CSV with one row per site.

  ![Dashboard](figures/fig6_dashboard.png)
  *Figure 6. The dashboard after a live run on three merchant sites on the paid tier (8.2 s; 19 s on the free
  tier): two are cleared, and bang-olufsen.com goes to HUMAN_REVIEW with its flag, the payment gateways found and
  three written reasons.*
- **Tools:** Python, FastAPI, httpx, BeautifulSoup with lxml, pandas, pydantic, Groq (free tier) or OpenRouter (paid),
  Playwright for optional browser rendering, pytest and GitHub.
- **Code** (`src/mris/`): `scraper/`, `processing/`, `rules/`, `llm/`, `decision/`, `eval/` and `api.py`. All
  thresholds are in `config/config.yaml`.
- **Challenges:** bot protection and robots.txt; provider rate limits (24 of 101 sites failed in our first run until
  we added token pacing); a CPU-bound crawler; an LLM whose confidence was always high; and labels that needed a
  second look.

---

## 8. Conclusion

MRIS turns a merchant website into a structured, checkable risk assessment with one LLM call. It misses 1 of 56
risky merchants, clears about a quarter of low-risk ones, assesses 101 sites in 38 seconds on a paid tier and ran
over 10,000 sites in 5.8 hours.

### Requirements and results

| Sponsor requirement | Result | Status |
|---|---|---|
| Accept a list of URLs; return JSON or CSV | API, command line and dashboard | Met |
| Route each merchant with reasons | Documented decision tree, written reasons and confidence | Met |
| Few risky merchants missed (priority) | 1 of 56 (1.8%); 1-3 of 54 over ten repeated runs | Met |
| Reduce manual reviews | 24% of low-risk sites cleared; 25-30% over ten runs | Partly met |
| Five risk flags | Recall: Terms 0.95, refund 0.80, contact 0.67, delivery 0.46, restricted 0.13 | Partly met |
| MCC and NAICS codes | 40% and 44% exact; 42-46% and 45-48% over ten runs | Partly met |
| Checkout, gateways, domain age, address | Detected by rules; not measured against labels | Built, not measured |
| 100 websites in 60 seconds | 37.9 s on a paid tier; 927 s on the free tier | Met on a paid tier |
| Validation over 10,000 websites | 9,754 of 10,000 assessed in 5.8 hours; no labels, so no accuracy | Partly met |

### Future work

1. **Better page coverage:** faster JavaScript rendering, and reading checkout and product pages.
2. **Fewer uncertain answers:** a lighter queue or a second question for reviews with no risk flag; asking twice
   where routing is borderline.
3. **More labels:** a second labelled set and labeller, and a random labelled sample of the 10,000 sites to measure
   accuracy at scale and per industry.
4. **Clearer industry definitions** for neighbouring codes, agreed with the sponsor.
5. **Saving and resuming large batches** inside MRIS, with a slower lane for Shopify.

### Final thoughts

An LLM is most valuable when it is not trusted blindly. Rules settled most questions, the model handled language,
and the code checked the model. Measuring every change against hand labels told us which ideas worked, and checking
the labels taught us as much as checking the model.

---

## References

Brier, G. W. (1950). Verification of forecasts expressed in terms of probability. *Monthly Weather Review, 78*(1),
1-3.

Brinkmann, A., Primpeli, A., & Bizer, C. (2023). The Web Data Commons Schema.org data set series. *Companion
Proceedings of the ACM Web Conference 2023 (WWW '23 Companion)*. Association for Computing Machinery.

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
