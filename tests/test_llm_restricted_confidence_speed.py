"""Hybrid restricted-goods check, confidence scoring, answer cache and rate-limit pacing. No model calls."""
import asyncio
import importlib.util
import json
import time
from pathlib import Path

import httpx
import pandas as pd

from mris.config import get_config
from mris.decision.engine import decide
from mris.eval.metrics import fit_calibration, reliability
from mris.llm import analyze, cache, client as llm_client
from mris.llm.analyze import parse_llm_json
from mris.llm.confidence import calibrate, score_confidence
from mris.llm.judgements import apply_checks
from mris.llm.prompts import build_messages
from mris.rules.engine import run_rules
from mris.rules.restricted import find_restricted_hits, hits_for_prompt
from mris.schema import Page, RestrictedHit, RuleResult, SiteData

ALL = ["industry", "product_match", "refund", "delivery", "restricted"]
VAPE_PAGE = ("Shop disposable vapes and e-liquids in 20 flavours. Our glue gun and wine red sweaters are on sale. "
             "Returns are accepted within 30 days. To start a return, email us. Orders arrive in 3-5 days.")


def site(*pages):
    return SiteData(site_id=0, url="https://shop.test", domain="shop.test",
                    pages=[Page(page_type=t, url=f"https://shop.test/{t}", text=x) for t, x in pages])


def answer(**extra):
    base = {"industry_id": 56, "industry_conf": 0.9, "industry_evidence": "disposable vapes, e-liquids",
            "product_match": True, "product_conf": 0.9, "off_category_products": [],
            "refund_ambiguous": False, "refund_conf": 0.9, "refund_window_days": 30, "refund_process_stated": True,
            "refund_evidence": "Returns are accepted within 30 days",
            "delivery_risk": False, "delivery_conf": 0.9, "delivery_days_max": 5,
            "delivery_evidence": "Orders arrive in 3-5 days",
            "restricted_goods": True, "restricted_conf": 0.9, "restricted_categories": ["tobacco"],
            "restricted_evidence": "Shop disposable vapes and e-liquids"}
    base.update(extra)
    return json.dumps(base)


# ---------------- rules half of the hybrid check ----------------
def test_keywords_match_whole_words_and_plurals_only():
    hits = {h.category: h for h in find_restricted_hits(site(("home", VAPE_PAGE)))}
    assert set(hits) == {"tobacco"}                              # not "glue gun" (weapons) or "wine red" (alcohol)
    assert hits["tobacco"].count == 2 and set(hits["tobacco"].keywords) == {"vapes", "e-liquids"}
    assert "disposable vapes" in hits["tobacco"].snippets[0]
    assert find_restricted_hits(site(("home", "CBDesign studio builds websites"))) == []
    assert find_restricted_hits(site(("home", "Organic CBD oil, 500mg")))[0].category == "cannabis"


def test_hits_are_counted_on_all_pages_but_snippets_are_limited():
    page = "We stock ammunition for every rifle. " * 50
    h = find_restricted_hits(site(("home", "Outdoor gear"), ("other", page)))[0]
    assert h.category == "weapons" and h.count == 100 and len(h.snippets) == 3 and h.pages == ["other"]


def test_rules_engine_reports_hits():
    r = run_rules(site(("home", VAPE_PAGE)))
    assert r.restricted_hits[0].category == "tobacco" and "vapes" in r.restricted_keyword_hits


def test_snippets_go_into_the_prompt_before_the_website_text():
    hits = find_restricted_hits(site(("home", VAPE_PAGE)))
    block = hits_for_prompt(hits)
    msg = build_messages("SITE TEXT", ["restricted"], None, block)[-1]["content"]
    assert block and msg.index("Keyword matches elsewhere") < msg.index("Website text") and msg.endswith("SITE TEXT")
    assert "restricted_categories" in msg and "tobacco" in msg
    assert "Keyword matches" not in build_messages("SITE TEXT", ["restricted"])[-1]["content"]
    assert hits_for_prompt([]) == ""


# ---------------- LLM half + the decision ----------------
def checked(text=VAPE_PAGE, hits=None, **extra):
    return apply_checks(parse_llm_json(answer(**extra), ALL), text, hits)


def test_confirmed_category_gives_policy_and_evidence():
    j = checked().restricted_goods
    assert j.value is True and j.confidence == 0.9 and j.reason == "restricted: Tobacco and vaping"
    assert checked(restricted_categories=["counterfeit", "tobacco"]).restricted_goods.reason.startswith("prohibited:")


def test_unknown_categories_are_dropped():
    assert parse_llm_json(answer(restricted_categories=["tobacco", "fireworks", 7]), ALL).restricted_categories == ["tobacco"]


def test_many_unconfirmed_keyword_matches_send_to_review():
    strong = [RestrictedHit(category="weapons", count=5, keywords=["rifle"], snippets=["..."])]
    j = checked(hits=strong, restricted_goods=False, restricted_categories=[], restricted_evidence="")
    assert j.restricted_goods.value is False and j.restricted_goods.confidence == 0.5
    assert any("not confirmed by the model: weapons (5)" in n for n in j.notes)
    weak = [RestrictedHit(category="weapons", count=1)]
    assert checked(hits=weak, restricted_goods=False, restricted_categories=[]).restricted_goods.confidence == 0.9


def test_categories_with_a_no_answer_lower_confidence():
    j = checked(restricted_goods=False).restricted_goods                 # still lists "tobacco"
    assert j.confidence == 0.5


def test_restricted_review_reason_names_policy_and_quote():
    llm = score_confidence(checked(), site(("home", VAPE_PAGE), ("refund", VAPE_PAGE)))
    rules = RuleResult(has_terms=True, has_contact=True, refund_text_found=True, delivery_text_found=True)
    reasons = decide(site(("home", VAPE_PAGE)), rules, llm).review_reasons
    text = next(r for r in reasons if r.startswith("Possible restricted goods"))
    assert "restricted: Tobacco and vaping" in text and 'Evidence: "Shop disposable vapes and e-liquids"' in text


# ---------------- confidence scoring ----------------
def test_well_supported_answer_keeps_its_confidence():
    s = site(("home", VAPE_PAGE), ("refund", VAPE_PAGE), ("shipping", VAPE_PAGE))
    llm = score_confidence(checked(), s)
    assert llm.refund_ambiguous.confidence == 0.9 and llm.delivery_risk.confidence == 0.9
    assert llm.industry_confidence == 0.9 and llm.notes == []


def test_missing_evidence_and_missing_pages_lower_confidence():
    llm = score_confidence(checked(refund_evidence="", industry_evidence=""), site(("home", VAPE_PAGE)))
    assert llm.refund_ambiguous.confidence == round(0.9 * 0.85 * 0.85, 3)          # no quote, no refund page
    assert llm.delivery_risk.confidence == round(0.9 * 0.85, 3)                     # quote given, no shipping page
    assert llm.industry_confidence == round(0.9 * 0.85, 3)
    assert any("judged without a dedicated refund page" in n for n in llm.notes)


def test_a_no_restricted_goods_answer_needs_no_quote():
    s = site(("home", "We sell shoes and boots."))
    no = score_confidence(checked(text="We sell shoes and boots.", restricted_goods=False, restricted_categories=[],
                                  restricted_evidence=""), s)
    assert no.restricted_goods.confidence == 0.9
    yes = score_confidence(checked(text="We sell shoes and boots.", restricted_evidence=""), s)
    assert yes.restricted_goods.confidence == round(0.9 * 0.85, 3)


def test_calibration_map():
    table = {"refund": [(0.5, 0.4), (0.9, 0.7), (1.0, 0.8)]}
    assert calibrate("refund", 0.9, table) == 0.7
    assert abs(calibrate("refund", 0.7, table) - 0.55) < 1e-9
    assert calibrate("refund", 0.2, table) == 0.4 and calibrate("refund", 1.0, table) == 0.8
    assert calibrate("delivery", 0.9, table) == 0.9                                 # no points: unchanged


def test_calibration_file_is_applied(tmp_path):
    f = tmp_path / "cal.yaml"
    f.write_text("fields:\n  delivery: [[0.0, 0.0], [1.0, 0.5]]\n", encoding="utf-8")
    cfg = get_config().setdefault("confidence", {})
    old = cfg.get("calibration_file")
    cfg["calibration_file"] = str(f)
    try:
        s = site(("home", VAPE_PAGE), ("refund", VAPE_PAGE), ("shipping", VAPE_PAGE))
        assert score_confidence(checked(), s).delivery_risk.confidence == 0.45
    finally:
        cfg["calibration_file"] = old


def test_reliability_and_fitted_calibration():
    n = 20
    labels = pd.DataFrame({"url": [f"s{i}" for i in range(n)], "ambiguous_refund_policy": ["true"] * n})
    preds = pd.DataFrame({"url": [f"s{i}" for i in range(n)],
                          "flag_ambiguous_refund_policy": [True] * 15 + [False] * 5,      # 75% right
                          "refund_confidence": [0.95] * 10 + [0.75] * 10})
    rel = reliability(labels, preds)["refund"]
    assert rel["n"] == 20
    bands = {b["range"]: b for b in rel["bands"]}
    assert bands["0.9-1.0"]["accuracy"] == 1.0 and bands["0.7-0.8"]["accuracy"] == 0.5
    assert fit_calibration({"refund": rel}) == {"refund": [[0.75, 0.5], [0.95, 1.0]]}


# ---------------- answer cache ----------------
def _cfg_openai(tmp_path):
    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url="https://llm.test/v1", model="m", cache_dir=str(tmp_path), cache_ttl_days=7)
    return cfg, old


def test_cache_is_off_by_default_and_in_mock_mode(monkeypatch):
    monkeypatch.delenv("MRIS_LLM_CACHE", raising=False)
    assert cache.enabled() is False
    monkeypatch.setenv("MRIS_LLM_CACHE", "1")
    assert cache.enabled() is False                                  # tests run in mock mode


def test_cache_round_trip_and_expiry(tmp_path, monkeypatch):
    cfg, old = _cfg_openai(tmp_path)
    try:
        monkeypatch.setenv("MRIS_LLM_CACHE", "1")
        assert cache.enabled()
        k = cache.key([{"role": "user", "content": "a"}])
        assert k != cache.key([{"role": "user", "content": "b"}])
        assert cache.get(k) is None
        cache.put(k, '{"x": 1}')
        assert cache.get(k) == '{"x": 1}'
        data = json.loads((tmp_path / f"{k}.json").read_text())
        data["saved"] = time.time() - 8 * 86400
        (tmp_path / f"{k}.json").write_text(json.dumps(data))
        assert cache.get(k) is None                                  # older than cache_ttl_days
    finally:
        cfg.clear(); cfg.update(old)


def test_second_assessment_of_an_unchanged_site_uses_the_cache(tmp_path, monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": answer()}}]})

    cfg, old = _cfg_openai(tmp_path)
    monkeypatch.setenv("MRIS_LLM_CACHE", "1")
    s = site(("home", VAPE_PAGE))
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                a = await analyze.analyze_site(c, s, None)
                b = await analyze.analyze_site(c, s, None)
                return a, b
        a, b = asyncio.run(go())
    finally:
        cfg.clear(); cfg.update(old)
    assert len(calls) == 1 and a == b and a.valid


# ---------------- rate-limit pacing ----------------
def test_reset_durations_are_parsed():
    assert llm_client.parse_duration("1m26.4s") == 86.4
    assert llm_client.parse_duration("929ms") == 0.929
    assert llm_client.parse_duration("2h") == 7200 and llm_client.parse_duration("soon") is None


def test_pacer_waits_only_when_the_budget_is_short():
    p = llm_client.TokenPacer()
    assert p.wait_for(3000) == 0.0                                   # nothing known yet
    p.update({"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "2000",
              "x-ratelimit-reset-tokens": "45s"})                    # refills 6000 tokens in 45 s
    assert p.wait_for(1500) == 0.0
    assert abs(p.wait_for(3000) - 7.5) < 1e-9                        # 1000 missing at 133.3 tokens/s


def test_pacer_sleeps_before_a_call_that_would_hit_429(monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]},
                              headers={"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "100",
                                       "x-ratelimit-reset-tokens": "59s"})

    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url="https://llm.test/v1", model="m", expected_output_tokens=400)
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                msgs = [{"role": "user", "content": "x" * 4000}]           # about 1000 + 400 tokens
                await llm_client.chat_json(c, msgs)                          # learns: only 100 tokens left
                await llm_client.chat_json(c, msgs)                          # must wait first
        asyncio.run(go())
    finally:
        cfg.clear(); cfg.update(old)
    assert len(slept) == 1 and 9 < slept[0] < 12                     # (1400 - 100) / (7900 / 59 s) = 9.7 s


# ---------------- benchmark script ----------------
def test_benchmark_scores_answers_against_labels():
    path = Path(__file__).resolve().parents[1] / "scripts" / "llm_benchmark.py"
    spec = importlib.util.spec_from_file_location("llm_benchmark", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    row = {"mcc": "5661", "refund": False, "delivery": True, "restricted": None}
    label = {"mcc": "5661", "ambiguous_refund_policy": "true", "delayed_delivery": "true", "restricted_goods": "false"}
    assert mod.score(row, label) == {"mcc_ok": True, "refund_ok": False, "delivery_ok": True}
    assert mod.score(row, None) == {}


def test_confirmed_sale_without_category_uses_the_keyword_matches():
    hits = [RestrictedHit(category="cannabis", count=12, keywords=["cbd"])]
    j = checked(hits=hits, restricted_categories=[]).restricted_goods
    assert j.value is True and j.reason == "restricted: Cannabis and CBD (category from keyword matches)"
    assert checked(restricted_categories=[]).restricted_goods.reason == ""          # no matches: no category


def test_prompt_defines_restricted_conf_as_certainty_not_probability():
    # Evaluation on 101 sites: "no restricted goods" answers came back with confidence ~0.1 (the model gave the
    # chance of restricted goods), so correct answers were sent to review as low confidence.
    msg = build_messages("TEXT", ["restricted"])[-1]["content"]
    assert "restricted_conf: how sure you are of your restricted_goods answer" in msg
    assert "not the chance that restricted goods are sold" in msg
