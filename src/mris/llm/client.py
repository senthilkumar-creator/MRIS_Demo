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
    daily_limit:     a per-day quota is used up (Groq "tokens per day (TPD)" / "requests per day (RPD)"):
                     retrying within minutes cannot help
    """

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None,
                 output_cut_off: bool = False, daily_limit: bool = False):
        super().__init__(message)
        self.status, self.retry_after, self.output_cut_off = status, retry_after, output_cut_off
        self.daily_limit = daily_limit


def _error_from_response(r: httpx.Response) -> LLMError:
    """Short, readable error (the full body can be long and may repeat the prompt)."""
    text = r.text[:2000]
    try:
        retry_after = float(r.headers["retry-after"]) if "retry-after" in r.headers else None
    except ValueError:
        retry_after = None
    # Groq: "json_validate_failed ... max completion tokens reached"; OpenAI-style servers: "length".
    # Groq through OpenRouter: "Failed to generate JSON" / "Failed to validate JSON" (HTTP 400, no reason given).
    # In the saved-page test these were answers cut off at 600 tokens: all succeeded with 1,200 (548-756 used).
    cut_off = ("max completion tokens" in text or "max_tokens" in text and "reached" in text
               or r.status_code == 400 and bool(_JSON_FAILED.search(text)))
    daily = r.status_code == 429 and bool(_DAILY.search(text))
    if daily:
        return LLMError(daily_limit_message(retry_after), 429, retry_after, daily_limit=True)
    reason = ("rate limit" if r.status_code == 429 else "answer cut off by output limit" if cut_off
              else "authentication failed" if r.status_code in (401, 403)
              else "not enough credit" if r.status_code == 402 else "server error")
    return LLMError(f"HTTP {r.status_code} ({reason})", r.status_code, retry_after, cut_off)


# Groq: "Rate limit reached ... on tokens per day (TPD): Limit 200000, Used 199355, Requested 2053."
_DAILY = re.compile(r"per day|\((?:TPD|RPD)\)", re.I)
_JSON_FAILED = re.compile(r"failed to (?:generate|validate) json", re.I)


def daily_limit_message(seconds: float | None) -> str:
    wait = f"; try again in about {max(1, round(seconds / 60))} min" if seconds else ""
    return f"HTTP 429 (daily limit of the LLM provider reached{wait})"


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
    with HTTP 429. Uses the x-ratelimit-* headers of each response (sent by Groq and OpenAI).

    Two rules:
      1. While the budget is unknown (no response seen yet, or just after waiting for a refill), only ONE call is
         in flight: its response reports the remaining budget. Without this a batch starts with several calls at
         once, and that first burst alone can exceed the limit.
      2. Once the budget is known, a call starts only if its estimated tokens fit; otherwise it waits for the
         bucket to refill (never longer than max_wait).
    Every acquire() must be followed by release(), also when the request fails.
    """

    def __init__(self):
        self.limit: int | None = None
        self.remaining: int | None = None
        self.reset_s: float | None = None        # seconds until the bucket is full again
        self.inflight = 0                        # calls started and not yet released
        self.reserved = 0                        # estimated tokens of those calls
        self.blocked_until = 0.0                 # time.monotonic() until which a daily quota is used up
        self._cond: asyncio.Condition | None = None

    def block(self, seconds: float | None) -> None:
        """A daily quota is used up: later calls fail at once instead of each asking the server again."""
        self.blocked_until = time.monotonic() + (seconds if seconds and seconds > 0 else 600.0)

    def blocked_for(self) -> float:
        """Seconds left of a daily-limit block (0 if none)."""
        return max(0.0, self.blocked_until - time.monotonic())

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

    def _condition(self) -> asyncio.Condition:
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    async def acquire(self, need: int, max_wait: float) -> float:
        """Wait until a call of about `need` tokens may start. Returns the seconds spent waiting for budget."""
        cond = self._condition()
        async with cond:                          # one caller decides at a time
            try:                                  # rule 1: unknown budget -> one call at a time
                await asyncio.wait_for(cond.wait_for(lambda: self.remaining is not None or self.inflight == 0),
                                       timeout=max_wait)
            except asyncio.TimeoutError:
                pass                              # a response that never comes must not stall the batch
            wait = min(self.wait_for(need), max_wait)     # rule 2: wait for the refill
            if wait > 0:
                await asyncio.sleep(wait)
                self.remaining = None             # unknown until the next response
            elif self.remaining is not None:
                self.remaining -= need
            self.inflight += 1
            self.reserved += need
            return wait

    async def release(self, headers=None, need: int = 0) -> None:
        """A call finished (or failed): free its slot and learn the budget from the response headers, if any.

        A response's headers were measured when the server handled it, before calls that started later had used
        anything, so the tokens still reserved by calls in flight are subtracted. (If the server had already
        counted them this is cautious, never optimistic.)"""
        cond = self._condition()
        async with cond:
            self.inflight = max(0, self.inflight - 1)
            self.reserved = max(0, self.reserved - need)
            if headers is not None:
                self.update(headers)
                if self.remaining is not None:
                    self.remaining -= self.reserved
            cond.notify_all()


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
        headers = {"Authorization": "Bearer " + os.environ.get(cfg.get("api_key_env", "MRIS_LLM_API_KEY"), "")}
        body = {"model": cfg["model"], "messages": messages, "temperature": cfg["temperature"],
                "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
        if cfg.get("reasoning_effort"):          # "thinking" models: keep reasoning small so the answer is not cut off
            body["reasoning_effort"] = cfg["reasoning_effort"]
        body.update(cfg.get("extra_body") or {})  # provider-specific fields (e.g. OpenRouter host choice)
        pacer = pacer_for(client)
        left = pacer.blocked_for()
        if left > 0:                             # daily quota used up earlier in this batch: do not call again
            raise LLMError(daily_limit_message(left), 429, left, daily_limit=True)
        if not cfg.get("rate_limit_pacing", True):
            pacer = None
        need = estimate_tokens(messages, cfg)
        if pacer is not None:
            await pacer.acquire(need, float(cfg.get("max_pacing_wait_seconds", 60)))
        try:
            r = await client.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                                  timeout=cfg["timeout_seconds"], json=body)
        except BaseException:
            if pacer is not None:
                await pacer.release(need=need)   # network error or cancellation: free the slot, budget unknown
            raise
        if pacer is not None:
            await pacer.release(r.headers, need)  # also for 429 answers: their headers report the budget
        if r.status_code >= 400:
            err = _error_from_response(r)
            if err.daily_limit:
                pacer_for(client).block(err.retry_after)
            raise err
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
