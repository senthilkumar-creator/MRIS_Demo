"""Compare LLM models (or prompt changes) on the same crawled sites: speed, tokens, failures, answers.

Each site is crawled ONCE, then every model gets the identical prompt, so differences come from the model.
Uses the provider settings in config/config.yaml (base_url, API key in MRIS_LLM_API_KEY) and its token usage
report. With --labels, answers are also scored against hand labels (MCC and the risk flags).

Usage (from the project root):
    python scripts/llm_benchmark.py --models openai/gpt-oss-20b,qwen/qwen3.8-27b --file data/urls_sample.csv --limit 10
    python scripts/llm_benchmark.py --models openai/gpt-oss-20b --urls 6pm.com adafruit.com --repeats 3
    python scripts/llm_benchmark.py --models a,b --labels data/labels_dev.csv

Calls count against the provider's rate limits; the script paces itself with the same TokenPacer as the
pipeline. Reasoning effort: models starting with "openai/gpt-oss" get llm.reasoning_effort from config.
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402
import pandas as pd  # noqa: E402

from mris.cli import read_urls, unique_urls  # noqa: E402
from mris.config import get_config  # noqa: E402
from mris.llm.analyze import fields_to_ask, parse_llm_json  # noqa: E402
from mris.llm.client import estimate_tokens, pacer_for  # noqa: E402
from mris.llm.judgements import apply_checks  # noqa: E402
from mris.llm.prompts import build_messages  # noqa: E402
from mris.processing.clean import clean_site, text_for_llm  # noqa: E402
from mris.rules.engine import run_rules  # noqa: E402
from mris.rules.restricted import hits_for_prompt  # noqa: E402
from mris.scraper.fetcher import fetch_site, make_client  # noqa: E402
from mris.scraper.policy import CrawlPolicy  # noqa: E402


async def crawl(urls):
    sites = []
    async with make_client() as web:
        for i, u in enumerate(urls):
            s = await fetch_site(web, i, u, CrawlPolicy())
            if s.status.value != "ok":
                print(f"skip {u}: {s.status.value}", file=sys.stderr)
                continue
            clean_site(s)
            rules = run_rules(s)
            text = text_for_llm(s, get_config()["llm"]["max_chars_per_site"])
            hits = hits_for_prompt(rules.restricted_hits)
            sites.append((u, rules, text, hits, build_messages(text, fields_to_ask(rules), None, hits)))
    return sites


async def call(client, model, messages, cfg):
    body = {"model": model, "messages": messages, "temperature": cfg.get("temperature", 0),
            "max_tokens": int(cfg.get("max_output_tokens", 600)) * 2, "response_format": {"type": "json_object"}}
    if model.startswith("openai/gpt-oss") and cfg.get("reasoning_effort"):
        body["reasoning_effort"] = cfg["reasoning_effort"]
    pacer = pacer_for(client)
    need = estimate_tokens(messages, cfg)
    await pacer.acquire(need, 60)
    t = time.perf_counter()
    try:
        r = await client.post(cfg["base_url"].rstrip("/") + "/chat/completions", json=body,
                              timeout=cfg["timeout_seconds"],
                              headers={"Authorization": "Bearer " + os.environ.get("MRIS_LLM_API_KEY", "")})
    except BaseException:
        await pacer.release(need=need)
        raise
    await pacer.release(r.headers, need)
    return r, time.perf_counter() - t


def score(row, label):
    out = {}
    if label is None:
        return out
    mcc = str(label.get("mcc") or "").strip()
    if mcc and mcc.lower() != "nan":
        out["mcc_ok"] = row["mcc"] == mcc
    for flag, field in (("ambiguous_refund_policy", "refund"), ("delayed_delivery", "delivery"),
                        ("restricted_goods", "restricted")):
        v = str(label.get(flag) or "").strip().lower()
        if v in ("true", "false", "1", "0", "yes", "no") and row[field] is not None:
            out[f"{field}_ok"] = row[field] == (v in ("true", "1", "yes"))
    return out


async def main(a):
    cfg = get_config()["llm"]
    urls = unique_urls(list(a.urls) + (read_urls(Path(a.file)) if a.file else []))[: a.limit or None]
    labels = {}
    if a.labels:
        df = pd.read_csv(a.labels, dtype=str)
        labels = {r["url"]: r for r in df.to_dict("records")}
        urls = urls or list(labels)[: a.limit or None]
    sites = await crawl(urls)
    rows = []
    async with httpx.AsyncClient() as client:
        for model in a.models.split(","):
            for rep in range(a.repeats):
                for u, rules, text, hits, messages in sites:
                    r, dt = await call(client, model, messages, cfg)
                    row = {"model": model, "url": u, "run": rep + 1, "seconds": round(dt, 2), "http": r.status_code}
                    if r.status_code == 200:
                        j = r.json()
                        use = j.get("usage") or {}
                        row.update(prompt_tokens=use.get("prompt_tokens"), output_tokens=use.get("completion_tokens"),
                                   reasoning_tokens=(use.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                                   cached_tokens=(use.get("prompt_tokens_details") or {}).get("cached_tokens"))
                        try:
                            llm = apply_checks(parse_llm_json(j["choices"][0]["message"]["content"], fields_to_ask(rules)),
                                               text + ("\n" + hits if hits else ""), rules.restricted_hits)
                            row.update(parsed=True, mcc=llm.mcc, refund=llm.refund_ambiguous.value,
                                       delivery=llm.delivery_risk.value, restricted=llm.restricted_goods.value)
                        except (ValueError, KeyError, TypeError):
                            row.update(parsed=False, mcc=None, refund=None, delivery=None, restricted=None)
                        row.update(score(row, labels.get(u)))
                    rows.append(row)
                    print(json.dumps(row), file=sys.stderr)
    df = pd.DataFrame(rows)
    summary = []
    for model, g in df.groupby("model", sort=False):
        ok = g[g["http"] == 200]
        s = {"model": model, "calls": len(g), "http_errors": int((g["http"] != 200).sum()),
             "parse_failures": int((~ok["parsed"].astype(bool)).sum()) if "parsed" in ok else 0,
             "median_seconds": statistics.median(g["seconds"]) if len(g) else None}
        for c in ("prompt_tokens", "output_tokens", "reasoning_tokens", "cached_tokens"):
            if c in ok and ok[c].notna().any():
                s[f"avg_{c}"] = round(float(ok[c].mean()), 1)
        for c in [c for c in ok.columns if c.endswith("_ok")]:
            s[c.replace("_ok", "_accuracy")] = round(float(ok[c].dropna().astype(bool).mean()), 3)
        if a.repeats > 1 and "mcc" in ok:
            same = ok.groupby("url")[["mcc", "refund", "delivery", "restricted"]].nunique(dropna=False).eq(1).all(axis=1)
            s["same_answer_every_run"] = round(float(same.mean()), 3)
        summary.append(s)
    print(json.dumps(summary, indent=2))
    if a.out:
        df.to_csv(a.out, index=False)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", required=True, help="comma-separated model ids")
    ap.add_argument("--urls", nargs="*", default=[])
    ap.add_argument("--file", help="CSV / TXT with URLs")
    ap.add_argument("--labels", help="labelled CSV (labels_template.csv format) to score answers")
    ap.add_argument("--limit", type=int, default=0, help="use at most this many sites")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--out", help="write every call to this CSV")
    asyncio.run(main(ap.parse_args()))
