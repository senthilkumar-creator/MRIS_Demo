# Labelling Guide: Benchmark Data Set for MRIS

## 1. Purpose

A labelled data set is a list of merchant websites where a **person** has recorded the correct answers: the
routing decision, the industry codes and the risk flags a careful analyst would give after reviewing the site.
It is the answer key used to measure MRIS:

- routing agreement and false-negative rate (risky sites MRIS would let through),
- precision and recall per risk flag,
- MCC / NAICS accuracy and product / industry match,
- confidence calibration and the 0.70 threshold,
- model choice (`scripts/llm_benchmark.py --labels`).

The labels must follow the **same definitions MRIS uses** (this guide), otherwise MRIS and the labellers would
disagree by design rather than by error.

## 2. Ground rules

1. **Label blind.** Do not look at MRIS output for a site (dashboard, API, `label_candidates.csv`) before you
   have saved your labels. Starting from MRIS's answers makes it look more accurate than it is.
2. **Use a normal browser** and review what any visitor can see: home page, product / catalog pages, Terms,
   refund / returns page, shipping page, contact page, footer. Do not log in, create accounts or buy anything.
3. **About 10-15 minutes per site.** If you cannot decide a column after that, follow the "unsure" rule for that
   column (section 4) and explain in `notes`.
4. **Skip sites you cannot assess** (down, "under construction", a login wall, a bot check you cannot pass as a
   normal visitor, a language you cannot read with a browser translation). Delete the row and list the URL and
   reason in a short message to the team. Do not guess.
5. **Never edit the `url` column.** Evaluation matches rows to MRIS results by this exact text.
6. **Values:** `true` / `false` in lower case; `HUMAN_REVIEW` / `NO_HUMAN_REVIEW` in upper case; codes as text
   ("5661", not 5661.0). Save as CSV (UTF-8). In Excel, format the `mcc`, `naics` and `declared_mcc` columns as
   Text before typing, or leading zeros and formats can change.

## 3. Files and workflow

> **Scope (December 2026):** only the 101-site set `data/List_100SItes_ManualData.csv` was labelled, and all reported
> figures come from it. The dev / test / double-check split below is the original plan, kept for later use
> (`docs/llm_validation_plan.md` section 4.1).

`scripts/select_label_sites.py` creates the files (see its `--help`):

| File | Who uses it | Content |
|---|---|---|
| `data/labels_dev.csv` | labellers | about 2/3 of the sites; used to tune thresholds and calibration |
| `data/labels_test.csv` | labellers | about 1/3 of the sites; **only for the final measurement** |
| `data/labels_double_check.csv` | a second labeller | 25 sites from the dev set, labelled again independently |
| `data/label_candidates.csv` | script owner only | why each site was picked; **do not open while labelling** |

Workflow:

1. Agree who labels which rows (`reviewer` column = your initials).
2. Label the dev and test files. A second person labels `labels_double_check.csv` without looking at the first
   person's answers.
3. Compare the double-checked sites:
   `python scripts/select_label_sites.py agreement data/labels_dev.csv data/labels_double_check.csv`
   Discuss every disagreement, clarify this guide, fix the labels. Agreement below about 80% on a column means
   its definition is not clear enough yet.
4. Tune on the dev set: `python -m mris.eval.run_eval data/labels_dev.csv 3`
5. When tuning is finished, measure once on the test set: `python -m mris.eval.run_eval data/labels_test.csv`.
   Do not tune again after looking at test results; that would make the reported accuracy optimistic.

## 4. Columns

### `reviewer`
Your initials.

### `mcc`, `naics`: industry classification
Pick **one row of `config/industries.yaml`** (the same list MRIS chooses from) and copy its `mcc` and `naics`.

- The industry is what the merchant **sells**, not what it says about itself in a slogan.
- **Mixed catalog:** choose the category covering most of the products (a shoe shop that also sells some clothing
  is "Shoes"). Mention the second category in `notes`.
- **Marketplaces** (many independent sellers, e.g. Etsy-like sites): "Online marketplace or mixed general goods".
- **Unsure / nothing fits:** use "Other or unclear" (no codes) and leave both columns empty, with a note. Empty
  codes are skipped when MCC accuracy is computed.

### `declared_mcc`
Leave **empty** unless the team has the MCC the merchant itself declared (for example from an application
form). Never copy your own `mcc` here.

### `product_match`
Do the products or services actually sold match the industry?

- If `declared_mcc` is filled: compare with the **declared** industry.
- Otherwise: compare with the industry you chose in `mcc`.
- `false` when a clear part of the catalog belongs to another industry, e.g. a "marketing agency" that sells
  physical goods, or a clothing shop that also sells vape products. Name the off-category products in `notes`.
- **Unsure:** leave empty (it is then excluded from the product-match score).

### The five risk flags (always `true` or `false`)

An **empty flag counts as `false`** in the evaluation, so always fill all five.

#### `missing_terms_of_service`
`true` if you cannot find Terms of Service / Terms of Use / Terms and Conditions / Terms of Sale / Conditions of
Use / User Agreement, either as a page or as a clearly labelled link (a footer link just called "Terms" counts).
A privacy policy alone does **not** count. Check the footer, the checkout page and the account / help area.

#### `missing_contact_info`
`false` if **any one** of these is visible: an email address, a phone number, a contact form, a Contact page or
link ("Contact us", "Get in touch", also in other languages: "Kontakt", "Contacto"...), a help centre or
customer-service page that offers a way to contact the merchant, or a street address. "About us" or a FAQ link alone
does **not** count. On marketplaces, contact details in sellers' listings do not count; the operator's own must.
(Help centres were added in December 2026; MRIS counts a link to a help centre or customer-service page, because it
cannot see the contact option one click further in.)

#### `ambiguous_refund_policy`
Matches the MRIS flag, which covers both a **missing** and an **unclear** refund policy. `true` if **any** of:

- there is no refund or return policy at all;
- refunds are at the merchant's discretion without clear criteria ("refunds may be considered");
- statements about refunds contradict each other;
- the policy gives no time limit for returns (for example "within 30 days"), **or** does not explain how to
  request a return / refund.

`false` if the time limit and the procedure are both stated, **or** the policy clearly says all sales are final /
nothing is refundable (clear, even if strict). Exceptions such as "final sale items" or a restocking fee are fine
if they are stated clearly.

#### `delayed_delivery`
Matches the MRIS flag. Only for merchants that ship **physical goods**; for services and digital products, `false`.
`true` if **any** of:

- the longest standard delivery time stated is **more than 14 days** (the `max_delivery_days` setting;
  "2-3 weeks" = 21 days = `true`, "4-5 business days" = `false`);
- pre-order or backorder items have no expected ship date;
- the site states **no delivery time or delivery information at all**.

Count standard domestic shipping; ignore optional international or freight options unless they are the main way
the merchant ships.

#### `restricted_goods`
`true` if the site **sells** (not just mentions, bans or warns about) products in any category of
`config/restricted_goods.yaml`:

| Category | Examples |
|---|---|
| weapons and ammunition | firearms, ammunition, silencers, switchblades |
| illegal drugs and paraphernalia | cocaine, MDMA, psilocybin, drug paraphernalia |
| prescription medicine | prescription drugs sold without a prescription |
| cannabis and CBD | cannabis, CBD, THC products |
| tobacco and vaping | cigarettes, cigars, vapes, e-liquids, nicotine pouches |
| alcohol | spirits, beer, wine sold online |
| counterfeit and replica goods | "replica" or "1:1" designer goods |
| adult content and services | sex toys, pornography, escort services |
| gambling and betting | online casino, sports betting, lottery tickets |
| cryptocurrency and money transfer | buying / selling crypto, money transfer |

A pharmacy that requires a prescription, or a site that sells wine as one small part of a gift basket, is still
`true`: the flag sends the site to a person, who then checks licences. Write the category in `notes`.

### `decision`
What an analyst should do with this merchant, following the team's triage policy:

`HUMAN_REVIEW` if **any** of:

- one of the five flags is `true`;
- `product_match` is `false`;
- the industry is marked `high_risk: true` in `config/industries.yaml` (liquor, pharmacies, tobacco / vape,
  firearms, cannabis / CBD, gambling, adult, crypto / money transfer);
- the domain is **younger than 180 days**. Check the registration date at <https://lookup.icann.org>
  (registration / "created" date). If you cannot find it, ignore this point and write "domain age unknown" in
  `notes`.

Otherwise `NO_HUMAN_REVIEW`.

MRIS also sends sites to review for machine reasons (low confidence, unusable model answer, fetch problems).
Those are **not** labelling reasons: label what the merchant deserves, not what you think MRIS will do.

### `notes`
Short evidence for anything that was not obvious: where you found the refund window, which products are
off-category or restricted, why you left a column empty, "domain age unknown". Notes make disagreements quick to
resolve.

## 5. Common edge cases

| Situation | Label |
|---|---|
| Terms only inside the checkout flow (you can see the link without paying) | `missing_terms_of_service = false` |
| Refund policy only in an FAQ answer, but window and process are clear | `ambiguous_refund_policy = false` |
| "Free returns" with no time limit anywhere | `ambiguous_refund_policy = true` |
| "Ships in 1-2 business days" but no arrival time | use the stated time: `delayed_delivery = false` |
| Made-to-order goods, "allow 4-6 weeks" | `delayed_delivery = true` |
| Gift shop with a small wine section | `restricted_goods = true`, note "alcohol" |
| Site warns "beware of counterfeit sellers" | not a sale: `restricted_goods = false` |
| Only a contact form, no email or phone | `missing_contact_info = false` |
| Country-specific site of a global brand | label the site you reviewed, as it is |

## 6. Quality checklist (before handing in a file)

- [ ] Every row has `reviewer`, `decision` and all five flags filled with valid values.
- [ ] `mcc` / `naics` come from `config/industries.yaml`, or are both empty with a note.
- [ ] `url` cells are unchanged; skipped sites are deleted and reported.
- [ ] Notes explain every empty column and every non-obvious flag.
- [ ] You did not look at MRIS output before labelling.
