"""LLM client. Owner: Member 3 (setup + latency test).

Modes (config/config.yaml  llm.mode, or the MRIS_LLM_MODE environment variable):
  "ollama": a local Ollama server (https://ollama.com).   ollama pull llama3.1:8b
  "openai": any server that speaks the OpenAI chat API: hosted providers (for example Google Gemini or Groq
            through their OpenAI-compatible endpoints) or a local server such as vLLM / LM Studio.
            Set llm.base_url, llm.model and the API key in the environment variable MRIS_LLM_API_KEY.
  "mock":   a fixed, valid answer so the rest of the pipeline can be built and tested without any model.
"""
import asyncio
import json
import os
import re
import time
import weakref
import httpx
from ..config import get_config
from ..industries import categories


class LLMError(RuntimeError):
    """The model server refused or could not complete the request.

    status:          HTTP status code, if there was one
    retry_after:     seconds the server asked us to wait (rate limits), if it said
    output_cut_off:  the answer hit the output-token limit before the JSON was complete
    """

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None,
                 output_cut_off: bool = False):
        super().__init__(message)
        self.status, self.retry_after, self.output_cut_off = status, retry_after, output_cut_off


def _error_from_response(r: httpx.Response) -> LLMError:
    """Short, readable error (the full body can be long and may repeat the prompt)."""
    text = r.text[:2000]
    try:
        retry_after = float(r.headers["retry-after"]) if "retry-after" in r.headers else None
    except ValueError:
        retry_after = None
    # Groq: "json_validate_failed ... max completion tokens reached"; OpenAI-style servers: "length".
    cut_off = "max completion tokens" in text or "max_tokens" in text and "reached" in text
    reason = ("rate limit" if r.status_code == 429 else "answer cut off by output limit" if cut_off
              else "authentication failed" if r.status_code in (401, 403) else "server error")
    return LLMError(f"HTTP {r.status_code} ({reason})", r.status_code, retry_after, cut_off)


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def parse_duration(value: str | None) -> float | None:
    """'1m26.4s' -> 86.4, '929ms' -> 0.929 (format of the x-ratelimit-reset-* headers). None if unreadable."""
    if not value:
        return None
    parts = _DURATION.findall(value)
    if not parts:
        return None
    unit = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
    return sum(float(n) * unit[u] for n, u in parts)


class TokenPacer:
    """Waits before a call that would exceed the provider's tokens-per-minute limit, instead of letting it fail
    with HTTP 429. Uses the x-ratelimit-* headers of the previous response (sent by Groq and OpenAI)."""

    def __init__(self):
        self.limit: int | None = None
        self.remaining: int | None = None
        self.reset_s: float | None = None        # seconds until the bucket is full again
        self.lock: asyncio.Lock | None = None

    def update(self, headers) -> None:
        try:
            if "x-ratelimit-remaining-tokens" in headers:
                self.remaining = int(float(headers["x-ratelimit-remaining-tokens"]))
            if "x-ratelimit-limit-tokens" in headers:
                self.limit = int(float(headers["x-ratelimit-limit-tokens"]))
        except ValueError:
            return
        self.reset_s = parse_duration(headers.get("x-ratelimit-reset-tokens"))

    def wait_for(self, need: int) -> float:
        """Seconds to wait so that `need` tokens are available (0 if unknown or enough)."""
        if self.remaining is None or self.remaining >= need:
            return 0.0
        if not self.limit or not self.reset_s or self.limit <= self.remaining:
            return 1.0
        refill_per_s = (self.limit - self.remaining) / self.reset_s
        return (need - self.remaining) / refill_per_s

    async def acquire(self, need: int, max_wait: float) -> float:
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:                     # one caller at a time, so parallel calls do not all go at once
            wait = min(self.wait_for(need), max_wait)
            if wait > 0:
                await asyncio.sleep(wait)
                self.remaining = None             # unknown until the next response
            elif self.remaining is not None:
                self.remaining -= need
            return wait


_pacers: "weakref.WeakKeyDictionary[httpx.AsyncClient, TokenPacer]" = weakref.WeakKeyDictionary()


def pacer_for(client: httpx.AsyncClient) -> TokenPacer:
    if client not in _pacers:
        _pacers[client] = TokenPacer()
    return _pacers[client]


def estimate_tokens(messages: list, cfg: dict) -> int:
    """Rough cost of one call: about 4 characters per prompt token, plus a typical answer (reasoning included)."""
    return sum(len(m["content"]) for m in messages) // 4 + int(cfg.get("expected_output_tokens", 450))


async def chat_json(client: httpx.AsyncClient, messages: list, max_tokens: int | None = None) -> str:
    """Return the raw JSON text produced by the model. Raises LLMError if the server fails the request.

    max_tokens overrides llm.max_output_tokens for this call (used to retry an answer that was cut off).
    """
    cfg = get_config()["llm"]
    mode = cfg["mode"]
    max_tokens = max_tokens or cfg.get("max_output_tokens", 120)
    if mode == "mock":
        return _mock_answer(messages[-1]["content"])
    if mode == "openai":
        headers = {"Authorization": "Bearer " + os.environ.get("MRIS_LLM_API_KEY", "")}
        body = {"model": cfg["model"], "messages": messages, "temperature": cfg["temperature"],
                "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
        if cfg.get("reasoning_effort"):          # "thinking" models: keep reasoning small so the answer is not cut off
            body["reasoning_effort"] = cfg["reasoning_effort"]
        pacer = pacer_for(client) if cfg.get("rate_limit_pacing", True) else None
        if pacer is not None:
            await pacer.acquire(estimate_tokens(messages, cfg), float(cfg.get("max_pacing_wait_seconds", 60)))
        r = await client.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                              timeout=cfg["timeout_seconds"], json=body)
        if pacer is not None:
            pacer.update(r.headers)
        if r.status_code >= 400:
            raise _error_from_response(r)
        try:
            choice = r.json()["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("unexpected response format from the model server", r.status_code)
        if not isinstance(content, str) or not content.strip():
            raise LLMError("empty answer", r.status_code, output_cut_off=choice.get("finish_reason") == "length")
        return content
    r = await client.post(
        cfg["base_url"].rstrip("/") + "/api/chat",
        json={
            "model": cfg["model"],
            "messages": messages,
            "stream": False,
            "format": "json",                         # ask Ollama for valid JSON
            "options": {"temperature": cfg["temperature"], "num_predict": max_tokens},
        },
        timeout=cfg["timeout_seconds"],
    )
    r.raise_for_status()
    return r.json()["message"]["content"]


def _mock_answer(prompt: str) -> str:
    """Fake model for tests: looks only at the website text, not at the instructions."""
    low = prompt.split("Website text (may be cut off):", 1)[-1].lower()
    cats = categories()
    general = next((i for i, c in cats.items() if c["name"].startswith("Online marketplace")), max(cats))
    cat = general
    if any(w in low for w in ("firearm", "ammunition")):
        cat = next(i for i, c in cats.items() if c["name"].startswith("Firearms"))
    ans = {"industry_id": cat, "industry_conf": 0.9, "product_match": True, "product_conf": 0.9,
           "refund_ambiguous": False, "refund_conf": 0.85, "delivery_risk": False, "delivery_conf": 0.85,
           "restricted_goods": any(w in low for w in ("firearm", "ammunition", "counterfeit")), "restricted_conf": 0.9}
    return json.dumps(ans)
