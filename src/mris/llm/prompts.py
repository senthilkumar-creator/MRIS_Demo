"""Prompt for the LLM layer. Owners: Member 3 (industry / product match), Member 4 (risk questions).

Design (see docs/llm_detection_layer.md):
- the model answers with numbers, true/false and SHORT quotes copied from the page: an industry number from
  config/industries.yaml (never MCC / NAICS codes: the code looks those up), plus facts such as a return window
  or a delivery time. The code checks the quotes against the page and turns the facts into decisions
  (llm/judgements.py), so thresholds live in config/config.yaml, not in the model's head.
- only the questions that rules cannot settle are asked (no refund text on the site = rules already know)
- the fixed instructions come FIRST and the website text LAST so the model server can reuse its work on the
  unchanged start of the prompt between calls
Keep the JSON keys in sync with analyze.parse_llm_json.
"""

from typing import Iterable, Optional
from ..industries import prompt_list
from ..rules.restricted import restricted_categories

SYSTEM_PROMPT = (
    "You are a merchant-risk analyst for a payment processor. Answer ONLY with one JSON object containing every "
    "requested key (null if unknown), no explanations. Base answers on the website text. Confidence is 0 to 1; "
    "use a low confidence when the text does not say. Evidence = a quote copied word for word from the text, "
    "at most 12 words, or \"\"."
)

# Each question contains a JSON template and its definition.
FIELDS = {
    "industry": (
        '"industry_id": 0, "industry_alt_id": null, "industry_conf": 0.0, "industry_evidence": ""',
        "industry_id: best matching number from the list (last number if unsure); for mixed catalogs the one "
        "covering most products, the second in industry_alt_id (else null). "
        "industry_evidence: 2-4 product words from the text, comma-separated."
    ),

    "product_match": (
        '"product_match": true/false/null, "product_conf": 0.0, "off_category_products": []',
        "product_match: the products or services sold match the industry you chose. "
        "off_category_products: up to 3 product kinds outside it ([] if none)."
    ),

    "refund": (
        '"refund_ambiguous": true/false/null, "refund_conf": 0.0, "refund_window_days": null, '
        '"refund_process_stated": true/false/null, "refund_discretionary": true/false/null, '
        '"refund_final_sale": true/false/null, "refund_contradiction": true/false/null, "refund_evidence": ""',
        "refund_ambiguous: evaluate the clarity of the merchant's refund or return policy. "
        "Return true if the policy contains vague eligibility conditions, contradictory statements, "
        "unclear refund procedures, missing applicable refund deadlines, or undefined exceptions. "
        "Statements such as 'refunds may be considered' or 'refunds are at our discretion' "
        "without clear criteria indicate ambiguity. "
        "Return false if the policy clearly explains the applicable refund conditions, "
        "time limits, and request procedure. "
        "A clearly stated non-refundable or final-sale policy is not ambiguous solely "
        "because refunds are unavailable. "
        "Return null with low confidence if the available website text is insufficient "
        "to evaluate the policy. "
        "Do not assume missing information when the website text may be truncated. "
        "Set refund_conf according to the strength and completeness of the available evidence. "
        "Facts: refund_window_days = days allowed to return (null if not stated); "
        "refund_process_stated = says how to request a return; "
        "refund_discretionary = refunds at the merchant's discretion without criteria; "
        "refund_final_sale = clearly all sales final; refund_contradiction = refund statements contradict; "
        "refund_evidence = the best supporting sentence."
    ),

    "delivery": (
        '"delivery_risk": true/false/null, "delivery_conf": 0.0, "delivery_days_max": null, '
        '"preorder": true/false/null, "preorder_dates_given": true/false/null, "delivery_evidence": ""',
        "delivery_risk: true if delivery times are unclear, very long, or pre-orders have no dates. "
        "Facts: delivery_days_max = longest standard delivery time in days ('4-5 business days' = 5, "
        "'2-3 weeks' = 21, same-day / next-day = 1; null if none); preorder = sells pre-order or backorder items; "
        "preorder_dates_given = those items have ship dates; delivery_evidence = the sentence stating the time."
    ),

    "restricted": (
        '"restricted_goods": true/false/null, "restricted_conf": 0.0, "restricted_categories": [], '
        '"restricted_evidence": ""',
        "restricted_goods: true if the site sells restricted or prohibited goods (weapons, drugs, counterfeit items "
        "and the categories below); false if the catalog is clearly ordinary goods; null only if you cannot tell "
        "what is sold. restricted_categories: ids of the categories it sells, from: "
        + ", ".join(restricted_categories()) + " ([] if none). restricted_evidence: a quote showing the sale. "
        "restricted_conf: how sure you are of your restricted_goods answer, not the chance that restricted goods "
        "are sold; a catalog of clearly ordinary goods is a confident false (for example 0.9)."
    ),
}

# Used instead of the product_match definition when the merchant declared an industry (for example in its
# application). Then the question is whether the site matches what the merchant said it sells.
DECLARED_PRODUCT_MATCH = (
    "product_match: the products or services sold match the merchant's DECLARED industry: \"{declared}\" "
    "(may differ from the one you chose). off_category_products: up to 3 product kinds outside it ([] if none)."
)

ALL_FIELDS = tuple(FIELDS)


def build_messages(text: str, asked: Optional[Iterable[str]] = None, declared: Optional[str] = None,
                   keyword_hits: str = "") -> list:
    """declared: name of the industry the merchant declared, if known; changes the product-match question.
    keyword_hits: restricted-goods keyword snippets from the whole site (rules/restricted.py), or ""."""
    asked = [f for f in ALL_FIELDS if asked is None or f in set(asked)]

    template = ", ".join(FIELDS[f][0] for f in asked)
    definitions = "\n".join(
        "- " + (DECLARED_PRODUCT_MATCH.format(declared=declared) if f == "product_match" and declared
                else FIELDS[f][1])
        for f in asked)

    user = (
        "Industries (choose one number):\n" + prompt_list() + "\n\n"
        "Return JSON with exactly these keys: {" + template + "}\n" + definitions +
        ("\n\n" + keyword_hits if keyword_hits else "") +
        "\n\nWebsite text (may be cut off):\n" + text
    )

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user}
    ]
