"""Optional on-disk cache of model answers. Owner: Member 3.

The key is a hash of the model name and the exact messages (which include the page text), so a re-run on an
unchanged site costs nothing, and any change to the site, the prompt or the model gives a new key.
Only answers that parsed successfully are stored.

Off by default (llm.cache_enabled in config/config.yaml, or MRIS_LLM_CACHE=1): evaluation runs that measure
run-to-run stability must call the model every time.
"""
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Optional

from ..config import ROOT, get_config


def enabled() -> bool:
    cfg = get_config()["llm"]
    if cfg.get("mode") == "mock":
        return False
    env = os.environ.get("MRIS_LLM_CACHE")
    if env is not None:
        return env.strip().lower() not in ("", "0", "false", "no")
    return bool(cfg.get("cache_enabled", False))


def _dir() -> Path:
    d = get_config()["llm"].get("cache_dir", ".cache/llm")
    return Path(d) if os.path.isabs(d) else ROOT / d


def key(messages: list) -> str:
    cfg = get_config()["llm"]
    blob = json.dumps({"model": cfg.get("model"), "mode": cfg.get("mode"), "temperature": cfg.get("temperature"),
                       "messages": messages}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def get(k: str) -> Optional[str]:
    path = _dir() / f"{k}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ttl_days = float(get_config()["llm"].get("cache_ttl_days", 7))
    if time.time() - float(data.get("saved", 0)) > ttl_days * 86400:
        return None
    return data.get("answer")


def put(k: str, answer: str) -> None:
    try:
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{k}.tmp"
        tmp.write_text(json.dumps({"saved": time.time(), "answer": answer}), encoding="utf-8")
        tmp.replace(d / f"{k}.json")
    except OSError:
        pass                                  # a cache that cannot be written must not fail the assessment
