"""LLM client. Owner: Member 3 (setup + latency test).

Modes (config/config.yaml  llm.mode, or the MRIS_LLM_MODE environment variable):
  "ollama": a local Ollama server (https://ollama.com).   ollama pull llama3.1:8b
  "openai": any server that speaks the OpenAI chat API: hosted providers (for example Google Gemini or Groq
            through their OpenAI-compatible endpoints) or a local server such as vLLM / LM Studio.
            Set llm.base_url, llm.model and the API key in the environment variable MRIS_LLM_API_KEY.
  "mock":   a fixed, valid answer so the rest of the pipeline can be built and tested without any model.
"""
import json
import os
import re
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
        r = await client.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                              timeout=cfg["timeout_seconds"], json=body)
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
