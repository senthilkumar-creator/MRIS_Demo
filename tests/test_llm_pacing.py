"""Rate-limit pacing: no burst at the start of a batch, slots always released, 429 retries. No real model calls."""
import asyncio
import json

import httpx
import pytest

from mris.config import get_config
from mris.llm import analyze, client as llm_client
from mris.schema import Page, SiteData

MSGS = [{"role": "user", "content": "x" * 4000}]         # about 1,000 prompt tokens + expected output
GOOD = {"choices": [{"message": {"content": '{"industry_id": 2, "industry_conf": 0.9, "industry_evidence": "shoes", '
                                            '"product_match": true, "product_conf": 0.9, "restricted_goods": false, '
                                            '"restricted_conf": 0.9}'}}]}
BUDGET = {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "7900", "x-ratelimit-reset-tokens": "1s"}


@pytest.fixture
def openai_mode():
    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url="https://llm.test/v1", model="m", expected_output_tokens=400,
               rate_limit_pacing=True, max_pacing_wait_seconds=5)
    yield cfg
    cfg.clear(); cfg.update(old)


def test_batch_start_sends_one_call_until_the_budget_is_known(openai_mode):
    state = {"now": 0, "max_before_first_answer": 0, "max": 0, "answered": False}

    async def handler(request):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        if not state["answered"]:
            state["max_before_first_answer"] = max(state["max_before_first_answer"], state["now"])
        await asyncio.sleep(0.05)
        state["now"] -= 1
        state["answered"] = True
        return httpx.Response(200, json=GOOD, headers=BUDGET)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await asyncio.gather(*(llm_client.chat_json(c, MSGS) for _ in range(6)))

    asyncio.run(go())
    assert state["max_before_first_answer"] == 1          # old behaviour: all 6 at once
    assert state["max"] > 1                               # once the budget is known, calls run in parallel


def test_known_budget_limits_parallel_calls(openai_mode):
    state = {"now": 0, "max": 0}
    tight = {**BUDGET, "x-ratelimit-remaining-tokens": "3000"}   # room for 2 calls of ~1,400 tokens

    async def handler(request):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.05)
        state["now"] -= 1
        return httpx.Response(200, json=GOOD, headers=tight)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await llm_client.chat_json(c, MSGS)                  # learn the budget
            await asyncio.gather(*(llm_client.chat_json(c, MSGS) for _ in range(5)))

    asyncio.run(go())
    assert state["max"] <= 2


def test_a_failed_request_releases_its_slot(openai_mode):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json=GOOD, headers=BUDGET)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            with pytest.raises(httpx.ConnectError):
                await llm_client.chat_json(c, MSGS)
            return await asyncio.wait_for(llm_client.chat_json(c, MSGS), timeout=2)   # must not hang

    assert json.loads(asyncio.run(go()))["industry_id"] == 2
    assert len(calls) == 2


# ---------------- 429 retries in analyze_site ----------------
SITE = SiteData(site_id=0, url="https://shop.test", pages=[Page(page_type="home", url="https://shop.test",
                                                                text="We sell shoes and boots. " * 20)])


def run_analyze(monkeypatch, responses):
    seen, slept = [], []

    def handler(request):
        seen.append(1)
        status, headers = responses[min(len(seen), len(responses)) - 1]
        body = GOOD if status == 200 else {"error": {"message": "Rate limit reached"}}
        return httpx.Response(status, json=body, headers=headers)

    real_sleep = asyncio.sleep

    async def fake_sleep(s):
        slept.append(s)
        await real_sleep(0)

    monkeypatch.setattr(analyze.asyncio, "sleep", fake_sleep)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await analyze.analyze_site(c, SITE)

    return asyncio.run(go()), seen, slept


def test_rate_limit_waits_do_not_use_up_attempts(openai_mode, monkeypatch):
    limited = (429, {"retry-after": "2"})
    result, seen, slept = run_analyze(monkeypatch, [limited, limited, limited, (200, BUDGET)])
    assert result.valid and len(seen) == 4                 # old behaviour: gave up after 3 attempts
    assert 2.0 in slept


def test_waits_up_to_a_minute_are_honoured(openai_mode, monkeypatch):
    result, seen, slept = run_analyze(monkeypatch, [(429, {"retry-after": "45"}), (200, BUDGET)])
    assert result.valid and 45.0 in slept                  # old limit was 30 s


def test_rate_limit_retries_are_bounded(openai_mode, monkeypatch):
    result, seen, _ = run_analyze(monkeypatch, [(429, {"retry-after": "1"})])
    assert not result.valid and "429" in result.error
    assert len(seen) == 1 + analyze.MAX_RATE_LIMIT_RETRIES


# ---------------- daily quota (Groq tokens per day) ----------------
DAILY = {"error": {"message": "Rate limit reached for model `m` in organization `o` service tier `on_demand` on "
                              "tokens per day (TPD): Limit 200000, Used 199355, Requested 2053. Please try again "
                              "in 10m8.256s.", "type": "tokens", "code": "rate_limit_exceeded"}}


def test_daily_limit_fails_the_batch_fast_with_a_clear_reason(openai_mode, monkeypatch):
    seen, slept = [], []

    def handler(request):
        seen.append(1)
        return httpx.Response(429, json=DAILY, headers={"retry-after": "609"})

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(analyze.asyncio, "sleep", fake_sleep)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return [await analyze.analyze_site(c, SITE) for _ in range(5)]

    results = asyncio.run(go())
    assert len(seen) == 1                                  # one request; the other 4 sites skip the call
    assert slept == []                                     # no retry waits
    for r in results:
        assert not r.valid and "daily limit of the LLM provider reached" in r.error
    assert "try again in about 10 min" in results[0].error


def test_per_minute_429_is_not_mistaken_for_the_daily_limit():
    r = httpx.Response(429, json={"error": {"message": "Rate limit reached ... on tokens per minute (TPM): "
                                                       "Limit 8000, Used 7000, Requested 2000."}},
                       headers={"retry-after": "8"})
    err = llm_client._error_from_response(r)
    assert not err.daily_limit and err.retry_after == 8.0 and "rate limit" in str(err)


def test_daily_limit_block_expires():
    pacer = llm_client.TokenPacer()
    pacer.block(0.01)
    assert pacer.blocked_for() > 0
    import time
    time.sleep(0.02)
    assert pacer.blocked_for() == 0


def test_openrouter_json_failure_counts_as_cut_off():
    # Groq through OpenRouter reports an answer cut off by max_tokens only as "Failed to generate JSON"
    for msg in ("Failed to generate JSON", "Failed to validate JSON"):
        r = httpx.Response(400, json={"error": {"message": f"Upstream error from Groq: {msg}. Please adjust your "
                                                           "prompt.", "code": 400}})
        err = llm_client._error_from_response(r)
        assert err.output_cut_off and "cut off" in str(err)
    other = llm_client._error_from_response(httpx.Response(400, json={"error": {"message": "model not found"}}))
    assert not other.output_cut_off
