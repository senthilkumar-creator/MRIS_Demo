"""MRIS_LLM_PROFILE=openrouter: own key, chosen hosts and parallel calls; without it the default setup is unchanged."""
import asyncio
import json

import httpx
import pytest
from mris.config import get_config
from mris.llm import client as llm_client


@pytest.fixture
def load(monkeypatch):
    def _load(profile=None):
        monkeypatch.delenv("MRIS_LLM_MODE", raising=False)
        monkeypatch.delenv("MRIS_LLM_PROFILE", raising=False)
        if profile:
            monkeypatch.setenv("MRIS_LLM_PROFILE", profile)
        monkeypatch.setenv("MRIS_LLM_API_KEY", "groq-key")
        monkeypatch.setenv("OPENROUTER_API_KEY", "router-key")
        get_config.cache_clear()
        return get_config()["llm"]
    yield _load
    get_config.cache_clear()


def send(n=1, status=200):
    """Make n calls at once; returns (requests seen, most calls in flight, errors)."""
    seen, now, most = [], 0, 0

    async def handler(request):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.02)
        now -= 1
        seen.append(request)
        return httpx.Response(status, json={"choices": [{"message": {"content": "{}"}}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await asyncio.gather(*(llm_client.chat_json(c, [{"role": "user", "content": "hi"}])
                                          for _ in range(n)), return_exceptions=True)
    results = asyncio.run(go())
    return seen, most, [r for r in results if isinstance(r, Exception)]


def test_openrouter_profile(load):
    cfg = load("openrouter")
    seen, most, errors = send(n=10)
    body = json.loads(seen[0].content)
    assert not errors and most == 10                       # no waiting for rate-limit headers it never sends
    assert str(seen[0].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer router-key"
    assert body["provider"]["order"][0] == "groq" and body["provider"]["allow_fallbacks"] is False
    assert body["model"] == "openai/gpt-oss-20b" and body["reasoning_effort"] == "low"
    assert cfg["max_output_tokens"] == 600                 # settings not in the profile come from config.yaml


def test_default_setup_is_unchanged(load):
    load()
    seen, _, errors = send()
    assert not errors and str(seen[0].url).startswith("https://api.groq.com/")
    assert seen[0].headers["authorization"] == "Bearer groq-key" and "provider" not in json.loads(seen[0].content)


def test_no_credit_is_reported_clearly(load):
    load("openrouter")
    _, _, errors = send(status=402)
    assert "not enough credit" in str(errors[0])
