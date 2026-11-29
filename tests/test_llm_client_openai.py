"""The 'openai' client mode works against any OpenAI-compatible server (hosted provider or local)."""
import asyncio
import http.server
import json
import threading

import httpx
from mris.config import get_config
from mris.llm import client as llm_client


class FakeAPI(http.server.BaseHTTPRequestHandler):
    seen = {}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAPI.seen = {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
        out = json.dumps({"choices": [{"message": {"content": '{"industry_id": 2, "industry_conf": 0.9}'}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def test_openai_compatible_mode(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeAPI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url=f"http://127.0.0.1:{srv.server_port}/v1", model="test-model")
    monkeypatch.setenv("MRIS_LLM_API_KEY", "secret-key")
    try:
        async def go():
            async with httpx.AsyncClient() as c:
                return await llm_client.chat_json(c, [{"role": "user", "content": "hi"}])
        raw = asyncio.run(go())
    finally:
        cfg.clear(); cfg.update(old); srv.shutdown()
    assert json.loads(raw)["industry_id"] == 2
    assert FakeAPI.seen["path"] == "/v1/chat/completions" and FakeAPI.seen["auth"] == "Bearer secret-key"
    assert FakeAPI.seen["body"]["model"] == "test-model" and FakeAPI.seen["body"]["max_tokens"] == old.get("max_output_tokens", 120)


# ---------- server errors must not crash the batch ----------
from mris.llm import analyze as llm_analyze
from mris.schema import Page, SiteData

SITE = SiteData(site_id=0, url="https://shop.example.com",
                pages=[Page(page_type="home", url="https://shop.example.com", text="We sell shoes and boots. " * 20)])
GOOD = {"choices": [{"message": {"content": '{"industry_id": 2, "industry_conf": 0.9, "industry_evidence": "shoes, boots", "product_match": true, '
                                            '"product_conf": 0.9, "restricted_goods": false, "restricted_conf": 0.9}'}}]}
CUT_OFF = {"error": {"message": "Failed to generate JSON.", "code": "json_validate_failed",
                     "failed_generation": "max completion tokens reached before generating a valid document"}}


def run_analyze(monkeypatch, responses):
    """Call analyze_site against a fake server that answers with `responses` in order."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        status, body, headers = responses[min(len(seen), len(responses)) - 1]
        return httpx.Response(status, json=body, headers=headers)

    cfg = get_config()["llm"]
    old = dict(cfg)
    cfg.update(mode="openai", base_url="https://llm.test/v1", model="test-model", max_output_tokens=400)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(llm_analyze.asyncio, "sleep", lambda s: real_sleep(0))   # do not really wait
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                return await llm_analyze.analyze_site(c, SITE)
        return asyncio.run(go()), seen
    finally:
        cfg.clear(); cfg.update(old)


def test_answer_cut_off_is_retried_with_a_larger_output_limit(monkeypatch):
    result, seen = run_analyze(monkeypatch, [(400, CUT_OFF, {}), (200, GOOD, {})])
    assert result.valid and result.industry_confidence == 0.9
    assert [r["max_tokens"] for r in seen] == [400, 800]


def test_rate_limit_waits_and_retries(monkeypatch):
    result, seen = run_analyze(monkeypatch, [(429, {"error": {"message": "Rate limit"}}, {"retry-after": "2"}),
                                             (200, GOOD, {})])
    assert result.valid and len(seen) == 2


def test_long_rate_limit_wait_fails_the_site_not_the_batch(monkeypatch):
    result, seen = run_analyze(monkeypatch, [(429, {"error": {"message": "Rate limit"}}, {"retry-after": "600"})])
    assert not result.valid and "429" in result.error and len(seen) == 1


def test_wrong_api_key_is_not_retried_and_does_not_raise(monkeypatch):
    result, seen = run_analyze(monkeypatch, [(401, {"error": {"message": "Invalid API Key"}}, {})])
    assert not result.valid and "authentication failed" in result.error and len(seen) == 1


def test_repeated_failures_give_an_invalid_result_instead_of_an_exception(monkeypatch):
    result, seen = run_analyze(monkeypatch, [(500, {"error": {"message": "boom"}}, {})])
    assert not result.valid and "HTTP 500" in result.error and len(seen) == llm_analyze.MAX_ATTEMPTS


def test_empty_answer_is_an_error_not_a_crash(monkeypatch):
    empty = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    result, seen = run_analyze(monkeypatch, [(200, empty, {}), (200, GOOD, {})])
    assert result.valid and [r["max_tokens"] for r in seen] == [400, 800]

