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

SYSTEM_PROMPT = (
    "You are a merchant-risk analyst for a payment processor. Answer ONLY with one short JSON object, "
    "no explanations. Base answers on the website text. If the text does not say, use null and a low confidence. "
    "Include every key of the requested JSON, even when the value is null. "
    "Confidence is a number from 0 to 1. Evidence fields are short quotes copied word for word from the website "
    "text (at most 12 words); use \"\" if there is none."
)

# Each question contains a JSON template and its definition.
FIELDS = {
    "industry": (
        '"industry_id": 0, "industry_alt_id": null, "industry_conf": 0.0, "industry_evidence": ""',
        "industry_id: the number of the best matching industry in the list above (use the last number if unsure). "
        "If the site sells several kinds of products, choose the industry covering most of the catalog and put the "
        "second one in industry_alt_id (otherwise null). "
        "industry_evidence: 2 to 4 product or service words copied from the text, separated by commas."
    ),

    "product_match": (
        '"product_match": true/false/null, "product_conf": 0.0, "off_category_products": []',
        "product_match: true if the products or services sold match the industry you chose. "
        "off_category_products: up to 3 kinds of products the site sells that do NOT belong to that industry "
        "(empty list if none)."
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
        "Facts: refund_window_days = the number of days customers have to return (null if not stated); "
        "refund_process_stated = the text explains how to request a return or refund; "
        "refund_discretionary = refunds are at the merchant's discretion without clear criteria; "
        "refund_final_sale = the policy clearly says all sales are final or nothing is refundable; "
        "refund_contradiction = two statements about refunds contradict each other; "
        "refund_evidence = the sentence that best supports your answer."
    ),

    "delivery": (
        '"delivery_risk": true/false/null, "delivery_conf": 0.0, "delivery_days_max": null, '
        '"preorder": true/false/null, "preorder_dates_given": true/false/null, "delivery_evidence": ""',
        "delivery_risk: true if delivery times are unclear, very long, or pre-orders have no dates. "
        "Facts: delivery_days_max = the longest standard delivery time stated, in days (for '4-5 business days' "
        "answer 5; for '2-3 weeks' answer 21; for 'same-day' or 'next-day' answer 1; null if no time is stated); "
        "preorder = the site sells pre-order or backorder items; "
        "preorder_dates_given = those items have expected ship dates; "
        "delivery_evidence = the sentence that states the delivery time."
    ),

    "restricted": (
        '"restricted_goods": true/false/null, "restricted_conf": 0.0',
        "restricted_goods: true if the site sells restricted or prohibited goods (weapons, drugs, counterfeit items); "
        "false if the visible catalog is clearly ordinary goods; null only if you cannot tell what is sold."
    ),
}

# Used instead of the product_match definition when the merchant declared an industry (for example in its
# application). Then the question is whether the site matches what the merchant said it sells.
DECLARED_PRODUCT_MATCH = (
    "product_match: true if the products or services sold match the merchant's DECLARED industry: \"{declared}\" "
    "(this may differ from the industry you chose). "
    "off_category_products: up to 3 kinds of products the site sells that do NOT belong to the declared industry "
    "(empty list if none)."
)

ALL_FIELDS = tuple(FIELDS)


def build_messages(text: str, asked: Optional[Iterable[str]] = None, declared: Optional[str] = None) -> list:
    """declared: name of the industry the merchant declared, if known; changes the product-match question."""
    asked = [f for f in ALL_FIELDS if asked is None or f in set(asked)]

    template = ", ".join(FIELDS[f][0] for f in asked)
    definitions = "\n".join(
        "- " + (DECLARED_PRODUCT_MATCH.format(declared=declared) if f == "product_match" and declared
                else FIELDS[f][1])
        for f in asked)

    user = (
        "Industries (choose one number):\n" + prompt_list() + "\n\n"
        "Return JSON with exactly these keys: {" + template + "}\n" + definitions +
        "\n\nWebsite text (may be cut off):\n" + text
    )

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user}
    ]
