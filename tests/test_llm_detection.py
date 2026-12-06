"""LLM detection layer: facts -> decisions, evidence checks, declared industry, evaluation. No model calls."""
import asyncio
import json

import httpx
import pandas as pd

from mris.config import get_config
from mris.decision.engine import decide
from mris.eval.metrics import evaluate, stability
from mris.industries import industry_for_mcc
from mris.llm import analyze
from mris.llm.analyze import parse_llm_json
from mris.llm.judgements import apply_checks, delivery_from_facts, quote_found, refund_from_facts
from mris.llm.prompts import build_messages
from mris.schema import (AssessRequest, DeliveryFacts, FieldJudgement, LLMResult, Page, RefundFacts, RuleResult,
                         SiteData)

PAGE = ("We sell boots, sneakers and sandals for the whole family. Returns are accepted within 30 days "
        "from the purchase date. To start a return, log into your account and print a label. "
        "Orders arrive in 4-5 business days.")
ALL = ["industry", "product_match", "refund", "delivery", "restricted"]


def answer(**extra):
    base = {"industry_id": 2, "industry_conf": 0.9, "industry_evidence": "boots, sneakers, sandals",
            "product_match": True, "product_conf": 0.9, "off_category_products": [],
            "refund_ambiguous": False, "refund_conf": 0.9, "refund_window_days": 30, "refund_process_stated": True,
            "refund_discretionary": False, "refund_final_sale": False, "refund_contradiction": False,
            "refund_evidence": "Returns are accepted within 30 days",
            "delivery_risk": False, "delivery_conf": 0.9, "delivery_days_max": 5, "preorder": False,
            "preorder_dates_given": None, "delivery_evidence": "Orders arrive in 4-5 business days",
            "restricted_goods": False, "restricted_conf": 0.9}
    base.update(extra)
    return json.dumps(base)


def checked(**extra):
    return apply_checks(parse_llm_json(answer(**extra), ALL), PAGE)


# ---------------- parsing ----------------
def test_facts_are_parsed():
    r = parse_llm_json(answer(refund_window_days="30 days", delivery_days_max=21.0, industry_alt_id=1,
                              off_category_products=["handbags", 7, None, "hats", "belts"]), ALL)
    assert r.refund_facts.window_days == 30 and r.delivery_facts.days_max == 21
    assert r.industry_alt == "Clothing and accessories"
    assert r.off_category_products == ["handbags", "7"]          # at most 3, non-text dropped


def test_alt_industry_equal_to_main_or_other_is_dropped():
    assert parse_llm_json(answer(industry_alt_id=2), ALL).industry_alt == ""
    assert parse_llm_json(answer(industry_alt_id=62), ALL).industry_alt == ""


def test_old_style_answer_still_works():
    raw = ('{"industry_id": 1, "industry_conf": 0.8, "product_match": true, "product_conf": 0.7, '
           '"refund_ambiguous": true, "refund_conf": 0.7, "delivery_risk": false, "delivery_conf": 0.9}')
    r = apply_checks(parse_llm_json(raw, ALL), "We sell shirts. Returns are possible. Orders ship quickly.")
    assert r.refund_ambiguous.value is True and r.refund_ambiguous.confidence == 0.7
    assert r.delivery_risk.value is False and r.notes == ["restricted: model left out restricted_conf"]
    # The page cross-check still applies to old-style answers: a stated window contradicts "ambiguous".
    assert apply_checks(parse_llm_json(raw, ALL), PAGE).refund_ambiguous.confidence == 0.5


# ---------------- facts -> decisions ----------------
def test_refund_rules():
    assert refund_from_facts(RefundFacts(window_days=30, process_stated=True))[0] is False
    assert refund_from_facts(RefundFacts(process_stated=True)) == (True, "no return window stated")
    assert refund_from_facts(RefundFacts(window_days=30, process_stated=False))[0] is True
    assert refund_from_facts(RefundFacts(discretionary=True, window_days=30, process_stated=True))[0] is True
    assert refund_from_facts(RefundFacts(final_sale=True))[0] is False
    assert refund_from_facts(RefundFacts()) == (None, "")


def test_delivery_rules():
    assert delivery_from_facts(DeliveryFacts(days_max=5), 14)[0] is False
    assert delivery_from_facts(DeliveryFacts(days_max=21), 14) == (True, "delivery takes up to 21 days (limit 14)")
    assert delivery_from_facts(DeliveryFacts(days_max=5, preorder=True, preorder_dates_given=False), 14)[0] is True
    assert delivery_from_facts(DeliveryFacts(), 14) == (None, "")


def test_delivery_limit_comes_from_config():
    cfg = get_config()["decision"]
    old = cfg.get("max_delivery_days")
    cfg["max_delivery_days"] = 3
    try:
        r = checked(delivery_risk=False)
    finally:
        cfg["max_delivery_days"] = old
    assert r.delivery_risk.value is True and "limit 3" in r.delivery_risk.reason


# ---------------- checks on the model's answer ----------------
def test_consistent_answer_keeps_confidence():
    r = checked()
    assert r.refund_ambiguous.value is False and r.refund_ambiguous.confidence == 0.9
    assert r.delivery_risk.value is False and r.notes == []


def test_verdict_contradicting_facts_is_overruled_and_sent_to_review():
    r = checked(refund_ambiguous=True)                           # facts say: 30 days + process = clear
    assert r.refund_ambiguous.value is False and r.refund_ambiguous.confidence == 0.5
    assert any("disagree" in n for n in r.notes)


def test_quote_not_on_page_lowers_confidence():
    r = checked(refund_evidence="Refunds are processed at our sole discretion")
    assert r.refund_ambiguous.confidence == 0.5 and r.refund_ambiguous.evidence == ""
    assert any("evidence not found" in n for n in r.notes)


def test_industry_words_not_on_page_lower_confidence():
    r = checked(industry_evidence="laptops, monitors, keyboards")
    assert r.industry_confidence == 0.5


def test_return_window_on_page_that_model_missed():
    r = checked(refund_ambiguous=True, refund_window_days=None, refund_process_stated=True)
    assert r.refund_ambiguous.value is True and r.refund_ambiguous.confidence == 0.5
    assert any("30-day return window" in n for n in r.notes)


def test_checks_can_be_switched_off():
    cfg = get_config()["decision"]
    cfg["evidence_check"] = False
    try:
        r = checked(refund_ambiguous=True)
    finally:
        cfg["evidence_check"] = True
    assert r.refund_ambiguous.value is True and r.refund_ambiguous.confidence == 0.9


def test_quote_matching_tolerates_small_differences():
    assert quote_found("Returns are accepted within 30 days.", PAGE)
    assert quote_found("returns are accepted within thirty 30 days", PAGE)   # one word changed
    assert not quote_found("All sales are final", PAGE)


# ---------------- declared industry ----------------
def test_declared_industry_lookup_and_prompt():
    assert industry_for_mcc("5661") == "Shoes"
    assert industry_for_mcc("5499") == "Specialty food and drink (non-alcohol) / Health supplements and vitamins"
    assert industry_for_mcc("0000") == "" and industry_for_mcc(None) == ""
    msg = build_messages("TEXT", ["product_match"], declared="Shoes")[-1]["content"]
    assert 'DECLARED industry: "Shoes"' in msg
    assert "DECLARED" not in build_messages("TEXT", ["product_match"])[-1]["content"]


def test_request_accepts_optional_declared_mcc():
    assert AssessRequest(urls=["a.com"]).declared_mcc == {}
    assert AssessRequest(urls=["a.com"], declared_mcc={"a.com": "5661"}).declared_mcc["a.com"] == "5661"


def test_declared_mcc_reaches_the_prompt_and_result(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": answer(product_match=False)}}]})

    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url="https://llm.test/v1", model="m")
    site = SiteData(site_id=0, url="https://shop.test", pages=[Page(page_type="home", url="https://shop.test", text=PAGE)])
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                return await analyze.analyze_site(c, site, None, declared_mcc="5691")
        r = asyncio.run(go())
    finally:
        cfg.clear(); cfg.update(old)
    assert 'DECLARED industry: "Clothing and accessories"' in seen[0]
    assert r.declared_mcc == "5691" and r.declared_industry == "Clothing and accessories"
    out = decide(site, RULES, r)
    assert out.requires_human_review
    assert any("does not match the declared industry 'Clothing and accessories'" in x for x in out.review_reasons)


# ---------------- decision output ----------------
RULES = RuleResult(has_terms=True, has_contact=True, refund_text_found=True, delivery_text_found=True)
SITE = SiteData(site_id=0, url="https://shop.test", pages=[Page(page_type="home", url="https://shop.test", text=PAGE)])


def test_review_reason_explains_with_facts_and_evidence():
    llm = checked(refund_window_days=None, refund_ambiguous=True, refund_evidence="To start a return, log into your account")
    reasons = decide(SITE, RULES, llm).review_reasons
    text = next(x for x in reasons if x.startswith("Ambiguous refund policy detected"))
    assert "no return window stated" in text and 'Evidence: "To start a return, log into your account"' in text


def test_clear_site_needs_no_review_and_output_keys_are_unchanged():
    out = decide(SITE, RULES, checked())
    assert not out.requires_human_review
    assert set(out.product_industry_match.model_dump()) == {"is_match", "confidence_score", "details"}


def test_product_details_list_off_category_products_and_second_industry():
    llm = checked(product_match=False, off_category_products=["vape pens"], industry_alt_id=1)
    out = decide(SITE, RULES, llm)
    assert "vape pens" in out.product_industry_match.details
    assert "Second industry on the site: 'Clothing and accessories'" in out.product_industry_match.details
    assert any("outside the category: vape pens" in x for x in out.review_reasons)


def test_checks_are_reported_in_validation_notes():
    out = decide(SITE, RULES, checked(refund_ambiguous=True))
    assert "Checks on the LLM answer" in out.llm_validation_notes and "disagree" in out.llm_validation_notes


# ---------------- evaluation ----------------
def test_mcc_accuracy_product_mismatch_and_stability():
    labels = pd.DataFrame({"url": ["a", "b", "c"], "decision": ["HUMAN_REVIEW"] * 3, "mcc": ["5661", "5691", ""],
                           "naics": ["", "", ""], "product_match": ["true", "false", ""]})
    preds = pd.DataFrame({"url": ["a", "b", "c"], "routing_decision": ["HUMAN_REVIEW"] * 3,
                          "mcc": ["5661", "5661", "5732"], "naics": ["458210"] * 3,
                          "product_match": [True, None, True]})
    m = evaluate(labels, preds)
    assert m["mcc_accuracy"] == 0.5 and m["mcc_labelled"] == 2 and "naics_accuracy" not in m
    assert m["product_mismatch"]["tp"] == 1 and m["product_mismatch"]["fp"] == 0
    run2 = preds.assign(mcc=["5661", "5691", "5732"])
    assert stability([preds, run2], ["mcc", "routing_decision"]) == {"mcc": 0.667, "routing_decision": 1.0}


def test_missing_confidence_key_is_reported():
    d = json.loads(answer())
    del d["product_conf"]
    r = parse_llm_json(json.dumps(d), ALL)
    assert r.product_match_confidence == 0.0 and r.notes == ["product_match: model left out product_conf"]
    assert "product_match: model left out product_conf" in decide(SITE, RULES, apply_checks(r, PAGE)).llm_validation_notes


# ---------------- delivery risk needs facts ----------------
NO_DELIVERY_FACTS = dict(delivery_risk=True, delivery_conf=0.9, delivery_days_max=None, preorder=False,
                         delivery_evidence="Orders arrive in 4-5 business days")


def test_delivery_risk_without_facts_is_unknown_and_goes_to_review_without_a_flag():
    llm = checked(**NO_DELIVERY_FACTS)
    assert llm.delivery_risk.value is None and llm.delivery_risk.confidence <= 0.5
    assert any("treated as unknown" in n for n in llm.notes)
    out = decide(SITE, RULES, llm)
    assert out.requires_human_review and not out.risk_flags.delayed_delivery
    assert any(r.startswith("Inconclusive LLM judgment: delivery timeline") for r in out.review_reasons)


def test_delivery_risk_with_facts_is_still_flagged():
    long_wait = checked(delivery_risk=True, delivery_days_max=30)
    undated = checked(delivery_risk=True, delivery_days_max=None, preorder=True, preorder_dates_given=False)
    assert long_wait.delivery_risk.value is True and "30 days" in long_wait.delivery_risk.reason
    assert undated.delivery_risk.value is True and "pre-order" in undated.delivery_risk.reason


def test_delivery_risk_needs_facts_can_be_switched_off():
    cfg = get_config()["decision"]
    old = cfg.get("delivery_risk_needs_facts")
    cfg["delivery_risk_needs_facts"] = False
    try:
        llm = checked(**NO_DELIVERY_FACTS)
    finally:
        cfg["delivery_risk_needs_facts"] = old
    assert llm.delivery_risk.value is True


# ---------------- unknown industry ("Other or unclear") ----------------
OTHER = dict(industry_id=62, industry_conf=0.9)          # 62 = "Other or unclear": no MCC / NAICS


def test_unknown_industry_goes_to_review_even_with_high_confidence():
    out = decide(SITE, RULES, checked(**OTHER))
    assert out.requires_human_review and out.industry_classification.mcc is None
    assert any(r.startswith("Industry could not be determined") for r in out.review_reasons)


def test_unknown_industry_without_delivery_text_is_flagged_as_missing_delivery_information():
    # Evaluation case: a card shop classed "Other or unclear" skipped the delivery check and was approved.
    rules = RuleResult(has_terms=True, has_contact=True, refund_text_found=True, delivery_text_found=False)
    llm = apply_checks(parse_llm_json(answer(**OTHER), ["industry", "product_match", "refund", "restricted"]), PAGE)
    out = decide(SITE, rules, llm)
    assert out.risk_flags.delayed_delivery
    assert "No delivery information found for a site selling physical goods" in out.review_reasons


def test_review_on_unknown_industry_can_be_switched_off_but_delivery_check_stays():
    cfg = get_config()["decision"]
    old = cfg.get("review_on_unknown_industry")
    cfg["review_on_unknown_industry"] = False
    try:
        clear = decide(SITE, RULES, checked(**OTHER))
        rules = RuleResult(has_terms=True, has_contact=True, refund_text_found=True, delivery_text_found=False)
        no_delivery = decide(SITE, rules, apply_checks(
            parse_llm_json(answer(**OTHER), ["industry", "product_match", "refund", "restricted"]), PAGE))
    finally:
        cfg["review_on_unknown_industry"] = old
    assert not clear.requires_human_review
    assert no_delivery.risk_flags.delayed_delivery and no_delivery.requires_human_review
