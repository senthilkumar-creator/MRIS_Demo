"""Measure how much MRIS results vary from run to run: crawl once, then repeat only the LLM and decision steps.

The websites cannot change between runs, so every difference comes from the model. All runs are reported (mean and
range), never only the best one.

Usage (project folder):
    python scripts/saved_page_test.py crawl                     # save the pages; run again to retry only failed sites
    python scripts/saved_page_test.py run --runs 5 --name base  # LLM + decision, 5 times on the saved pages

Files go to output/saved_pages/ (ignored by git): sites.jsonl (cleaned text and rule results, no raw HTML) and one
folder per test name with the predictions of every run and summary.json. The LLM provider comes from config.yaml, or
from MRIS_LLM_PROFILE=openrouter. The answer cache is switched off, otherwise every run would repeat the first one.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["MRIS_LLM_CACHE"] = "0"

import httpx  # noqa: E402
import pandas as pd  # noqa: E402

from mris.config import get_config  # noqa: E402
from mris.cpu import run_cpu  # noqa: E402
from mris.decision.engine import decide  # noqa: E402
from mris.eval.metrics import evaluate, stability  # noqa: E402
from mris.llm.analyze import analyze_site  # noqa: E402
from mris.pipeline import prepare_site, results_to_dataframe  # noqa: E402
from mris.rules.domain_age import lookup_domain_age  # noqa: E402
from mris.schema import FetchStatus, LLMResult, RuleResult, SiteData  # noqa: E402
from mris.scraper.fetcher import fetch_site, make_client  # noqa: E402
from mris.scraper.policy import CrawlPolicy  # noqa: E402

LABELS = ROOT / "data" / "List_100SItes_ManualData.csv"
OUT = ROOT / "output" / "saved_pages"


def load(folder: Path) -> dict:
    """{url: {"saved", "site", "rules"}} from sites.jsonl."""
    path = folder / "sites.jsonl"
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {r["url"]: r for r in rows}


async def crawl(urls: list, folder: Path) -> None:
    saved = load(folder)
    todo = [u for u in urls if u not in saved or saved[u]["site"]["status"] != "ok"]
    print(f"{len(urls)} sites, {len(urls) - len(todo)} already saved, crawling {len(todo)}")
    cfg, policy = get_config()["fetch"], CrawlPolicy()
    sem = asyncio.Semaphore(int(cfg["max_concurrent_sites"]))
    age_sem = asyncio.Semaphore(int(cfg.get("max_concurrent_domain_age", 8)))
    async with make_client() as web:
        async def one(i, url):
            async with sem:
                site = await fetch_site(web, i, url, policy)
            if site.pages:
                async with age_sem:
                    site.domain_age_days = await lookup_domain_age(web, site.domain)
            site, rules = await run_cpu(prepare_site, site)
            return {"url": url, "saved": time.strftime("%Y-%m-%d %H:%M"), "site": site.model_dump(mode="json"),
                    "rules": rules.model_dump(mode="json")}
        for row in await asyncio.gather(*(one(urls.index(u), u) for u in todo)):
            saved[row["url"]] = row
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "sites.tmp"
    tmp.write_text("".join(json.dumps(saved[u], ensure_ascii=False) + "\n" for u in saved), encoding="utf-8")
    tmp.replace(folder / "sites.jsonl")
    status = pd.Series([saved[u]["site"]["status"] for u in urls])
    print("status of all sites:", status.value_counts().to_dict())
    failed = [u for u in urls if saved[u]["site"]["status"] != "ok"]
    if failed:
        print("not saved (run crawl again later):", ", ".join(failed))


async def one_run(items: list) -> tuple:
    """(predictions, seconds, usage) of one pass over the saved sites."""
    cfg = get_config()["llm"]
    sem = asyncio.Semaphore(int(cfg.get("max_concurrent_calls", 6)))
    usage = {"calls": 0, "failed_calls": 0, "tokens": 0, "cost": 0.0, "hosts": {}}

    async def count(response):
        await response.aread()
        usage["calls"] += 1
        usage["failed_calls"] += response.status_code != 200
        try:
            data = response.json()
        except ValueError:
            return
        u = data.get("usage") or {}
        usage["tokens"] += u.get("total_tokens") or 0
        usage["cost"] += u.get("cost") or 0
        if response.status_code == 200:
            host = data.get("provider") or cfg["base_url"]
            usage["hosts"][host] = usage["hosts"].get(host, 0) + 1

    async with httpx.AsyncClient(event_hooks={"response": [count]}) as client:
        async def one(row):
            site, rules = SiteData(**row["site"]), RuleResult(**row["rules"])
            if site.status != FetchStatus.OK:
                return decide(site, rules, LLMResult(valid=False, error="skipped"))
            async with sem:
                llm = await analyze_site(client, site, rules, None)
            return decide(site, rules, llm)
        t = time.perf_counter()
        results = await asyncio.gather(*(one(r) for r in items))
        return results_to_dataframe(results), round(time.perf_counter() - t, 1), usage


def counts(labels: pd.DataFrame, pred: pd.DataFrame) -> dict:
    """Headline numbers for one run (sites that were fetched and labelled)."""
    d = labels[["url", "decision"]].merge(pred, on="url")
    risky, review = d["decision"].str.upper().eq("HUMAN_REVIEW"), d["routing_decision"].eq("HUMAN_REVIEW")
    m = evaluate(labels, pred)
    return {"missed": int((risky & ~review).sum()), "risky": int(risky.sum()),
            "cleared": int((~risky & ~review).sum()), "low_risk": int((~risky).sum()),
            "agreement": round(float((risky == review).mean()) * 100, 1),
            "mcc": round(m.get("mcc_accuracy", 0) * 100, 1), "naics": round(m.get("naics_accuracy", 0) * 100, 1),
            "unusable_answers": int(d["review_reasons"].fillna("").str.contains("LLM answer unusable").sum()),
            "missed_sites": d.loc[risky & ~review, "url"].tolist(), "per_flag": m.get("per_flag")}


def run(labels: pd.DataFrame, folder: Path, runs: int, name: str) -> None:
    saved = load(folder)
    items = [saved[u] for u in labels["url"] if u in saved and saved[u]["site"]["status"] == "ok"]
    if not items:
        raise SystemExit("no saved pages: run 'crawl' first")
    target = folder / name
    if target.exists():
        raise SystemExit(f"{target} exists. Use another --name, so that no earlier run is replaced.")
    target.mkdir(parents=True)
    cfg = get_config()["llm"]
    print(f"{len(items)} saved sites, {runs} runs, {cfg['model']} at {cfg['base_url']} (mode {cfg['mode']})")
    tables, rows = [], []
    for k in range(1, runs + 1):
        pred, seconds, usage = asyncio.run(one_run(items))
        pred.to_csv(target / f"run{k}.csv", index=False)
        row = {"run": k, "seconds": seconds, **counts(labels, pred), **usage}
        tables.append(pred)
        rows.append(row)
        print(f"run {k}: missed {row['missed']}/{row['risky']}, cleared {row['cleared']}/{row['low_risk']}, "
              f"agreement {row['agreement']}%, MCC {row['mcc']}%, NAICS {row['naics']}%, unusable answers "
              f"{row['unusable_answers']}, {seconds} s, ${usage['cost']:.4f}")
    df = pd.DataFrame(rows)
    ranges = {c: {"mean": round(float(df[c].mean()), 2), "min": float(df[c].min()), "max": float(df[c].max())}
              for c in ("missed", "cleared", "agreement", "mcc", "naics", "unusable_answers", "seconds")}
    changing = []
    if runs > 1:
        routes = pd.concat([t.set_index("url")["routing_decision"] for t in tables], axis=1)
        changing = routes.index[routes.nunique(axis=1) > 1].tolist()
    summary = {"sites": len(items), "model": cfg["model"], "base_url": cfg["base_url"], "mode": cfg["mode"],
               "when": time.strftime("%Y-%m-%d %H:%M"), "ranges": ranges,
               "same_in_every_run": stability(tables, ["routing_decision", "mcc"]),
               "sites_whose_decision_changed": changing, "cost": round(float(df["cost"].sum()), 4), "runs": rows}
    (target / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("\nmean (lowest to highest)")
    for c, r in ranges.items():
        print(f"  {c:17} {r['mean']:g} ({r['min']:g} to {r['max']:g})")
    print("same in every run:", summary["same_in_every_run"])
    print("decision changed between runs:", ", ".join(changing) or "none")
    print(f"total cost ${summary['cost']}; saved to {target}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["crawl", "run"])
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--name", default="base", help="folder name for this test's results")
    ap.add_argument("--folder", type=Path, default=OUT)
    ap.add_argument("--urls", nargs="*", help="only these labelled sites (for a quick try)")
    a = ap.parse_args()
    labels = pd.read_csv(LABELS, dtype=str, encoding="utf-8-sig")
    if a.urls:
        labels = labels[labels["url"].isin(a.urls)]
    if a.step == "crawl":
        asyncio.run(crawl(labels["url"].tolist(), a.folder))
    else:
        run(labels, a.folder, a.runs, a.name)


if __name__ == "__main__":
    main()
