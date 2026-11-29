"""Pick a balanced set of merchant sites to label by hand, and compare two labellers. See docs/labelling_guide.md.

select     Crawls a random pool of candidate URLs (respecting robots.txt), keeps the sites MRIS can fetch,
           limits how many sites of one brand are taken (many craigslist cities or Amazon countries add little),
           and balances likely-risky and ordinary sites using cheap rule signals: restricted-goods keywords,
           no Terms, no contact details, no refund or delivery text, young domain (with --domain-age).
           No LLM is called. Writes, in the labels_template.csv format with only `url` filled in:
             labels_dev.csv           ~2/3 of the sites (tuning)
             labels_test.csv          ~1/3 of the sites (final measurement only)
             labels_double_check.csv  sites from the dev set for a second, independent labeller
           and label_candidates.csv with the signals behind each choice (keep it away from labellers: it hints
           at the answers).
agreement  Compares two label files on the sites they share, column by column.

The signals only steer the sample towards sites where risks are likely; they are NOT labels.

Usage (from the project root):
    python scripts/select_label_sites.py select --file data/urls_sample.csv --n 150 --pool 450
    python scripts/select_label_sites.py select --file data/urls_sample.csv --extra data/risky_urls.txt --n 150
    python scripts/select_label_sites.py agreement data/labels_dev.csv data/labels_double_check.csv
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Buckets in priority order: a site matching several goes to the first. All but "ordinary" are "risky".
BUCKETS = ("restricted_keywords", "young_domain", "no_terms", "no_contact", "no_refund_text",
           "no_delivery_text", "ordinary")
FLAG_COLUMNS = ("delayed_delivery", "restricted_goods", "missing_terms_of_service", "ambiguous_refund_policy",
                "missing_contact_info")
COMPARE_COLUMNS = ("decision", "mcc", "naics", "product_match") + FLAG_COLUMNS
# Labels that are parts of a domain suffix rather than a brand ("amazon.co.uk" -> "amazon").
_SUFFIX_PARTS = {"com", "co", "org", "net", "gov", "edu", "ac", "ne", "or", "go", "gob", "biz", "info", "shop", "store"}


# ---------------- pure helpers (unit-tested) ----------------
def brand(url: str) -> str:
    """Rough brand of a URL: 'abilene.craigslist.org' -> 'craigslist', 'articulo.mercadolibre.com.ar' ->
    'mercadolibre', 'www.amazon.co.uk' -> 'amazon'. Good enough to stop one brand filling the sample."""
    host = urlsplit(url if "://" in url else "https://" + url).hostname or url
    labels = [x for x in host.lower().split(".") if x and x != "www"]
    while len(labels) > 1 and (len(labels[-1]) <= 2 or labels[-1] in _SUFFIX_PARTS):
        labels.pop()
    return labels[-1] if labels else host


def limit_per_brand(urls: list[str], max_per_brand: int) -> list[str]:
    seen: Counter = Counter()
    out = []
    for u in urls:
        b = brand(u)
        if seen[b] < max_per_brand:
            seen[b] += 1
            out.append(u)
    return out


def bucket_of(f: dict) -> str:
    """First matching bucket for a candidate's rule signals."""
    if f.get("restricted_hits"):
        return "restricted_keywords"
    if f.get("domain_age_days") is not None and f["domain_age_days"] < f.get("young_days", 180):
        return "young_domain"
    if not f.get("has_terms", True):
        return "no_terms"
    if not f.get("has_contact", True):
        return "no_contact"
    if not f.get("refund_text_found", True):
        return "no_refund_text"
    if not f.get("delivery_text_found", True):
        return "no_delivery_text"
    return "ordinary"


def choose(cands: list[dict], n: int, risky_share: float, rng: random.Random) -> list[dict]:
    """Up to n candidates: each risky bucket first gets up to n * risky_share sites (forced ones always count),
    then the rest is filled with ordinary sites, then with any remaining risky ones."""
    by_bucket: dict[str, list[dict]] = defaultdict(list)
    for c in cands:
        by_bucket[c["bucket"]].append(c)
    for lst in by_bucket.values():
        rng.shuffle(lst)
        lst.sort(key=lambda c: not c.get("forced"))           # forced (--extra) sites first, order kept stable
    chosen: list[dict] = []
    quota = max(1, round(n * risky_share))
    for b in BUCKETS[:-1]:
        take = by_bucket[b][:quota]
        chosen += take
        by_bucket[b] = by_bucket[b][len(take):]
    rest = by_bucket["ordinary"] + [c for b in BUCKETS[:-1] for c in by_bucket[b]]
    chosen += rest[: max(0, n - len(chosen))]
    return chosen[:n]


def split(chosen: list[dict], test_share: float, double_n: int, rng: random.Random):
    """(dev, test, double_check): test is stratified by bucket; double_check is spread over buckets in dev."""
    dev, test = [], []
    by_bucket: dict[str, list[dict]] = defaultdict(list)
    for c in chosen:
        by_bucket[c["bucket"]].append(c)
    for b in BUCKETS:
        lst = by_bucket.get(b, [])
        rng.shuffle(lst)
        k = round(len(lst) * test_share)
        test += lst[:k]
        dev += lst[k:]
    # round-robin over buckets so the double check is not all "ordinary"
    queues = [[c for c in dev if c["bucket"] == b] for b in BUCKETS]
    double: list[dict] = []
    while len(double) < min(double_n, len(dev)):
        for q in queues:
            if q and len(double) < double_n:
                double.append(q.pop(0))
    return dev, test, double


def _norm(column: str, value) -> str:
    v = str(value if value is not None else "").strip()
    if column in ("decision",):
        return v.upper()
    if column in ("mcc", "naics", "declared_mcc"):
        return v[:-2] if v.endswith(".0") else v
    return v.lower()


def agreement(a_rows: list[dict], b_rows: list[dict]) -> dict:
    """Per column: sites where both filled it in, share with the same value, and the disagreeing URLs."""
    a = {r["url"]: r for r in a_rows}
    b = {r["url"]: r for r in b_rows}
    shared = [u for u in a if u in b]
    out = {"shared_sites": len(shared), "columns": {}}
    for col in COMPARE_COLUMNS:
        pairs = [(u, _norm(col, a[u].get(col)), _norm(col, b[u].get(col))) for u in shared]
        pairs = [p for p in pairs if p[1] and p[2]]
        if not pairs:
            continue
        same = sum(1 for _, x, y in pairs if x == y)
        out["columns"][col] = {"compared": len(pairs), "agreement": round(same / len(pairs), 3),
                               "disagree": [f"{u}: {x} vs {y}" for u, x, y in pairs if x != y]}
    return out


# ---------------- crawling ----------------
async def crawl(urls: list[str], forced: set[str], domain_age: bool, young_days: int) -> list[dict]:
    from mris.config import get_config
    from mris.processing.clean import clean_site
    from mris.rules.domain_age import lookup_domain_age
    from mris.rules.engine import run_rules
    from mris.scraper.fetcher import fetch_site, make_client
    from mris.scraper.policy import CrawlPolicy

    cfg = get_config()["fetch"]
    sem = asyncio.Semaphore(max(1, int(cfg.get("max_concurrent_sites", 10))))
    policy = CrawlPolicy()
    out: list[dict] = []

    async def one(i: int, url: str, web) -> None:
        async with sem:
            site = await fetch_site(web, i, url, policy)
        row = {"url": url, "brand": brand(url), "forced": url in forced, "fetch_status": site.status.value}
        if site.status.value == "ok":
            clean_site(site)
            if domain_age:
                site.domain_age_days = await lookup_domain_age(web, site.domain)
            r = run_rules(site)
            row.update(has_terms=r.has_terms, has_contact=r.has_contact, refund_text_found=r.refund_text_found,
                       delivery_text_found=r.delivery_text_found, checkout=r.checkout_detected,
                       restricted_hits=";".join(f"{h.category}:{h.count}" for h in r.restricted_hits),
                       domain_age_days=site.domain_age_days, young_days=young_days,
                       pages=";".join(p.page_type for p in site.pages))
            row["bucket"] = bucket_of(row)
        out.append(row)
        done = len(out)
        if done % 25 == 0 or done == len(urls):
            print(f"  crawled {done}/{len(urls)}", file=sys.stderr)

    async with make_client() as web:
        await asyncio.gather(*(one(i, u, web) for i, u in enumerate(urls)))
    order = {u: i for i, u in enumerate(urls)}
    return sorted(out, key=lambda r: order[r["url"]])


def _template_columns() -> list[str]:
    with open(ROOT / "data" / "labels_template.csv", encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f))


def _write(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})


def _read(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def cmd_select(a) -> int:
    from mris.cli import read_urls, unique_urls

    rng = random.Random(a.seed)
    pool = unique_urls([u for f in a.file for u in read_urls(Path(f))])
    rng.shuffle(pool)
    pool = limit_per_brand(pool, a.max_per_brand)[: a.pool]
    extra = unique_urls(read_urls(Path(a.extra))) if a.extra else []
    urls = unique_urls(extra + pool)
    print(f"Crawling {len(urls)} candidates ({len(extra)} from --extra); no LLM calls...", file=sys.stderr)
    rows = asyncio.run(crawl(urls, set(extra), a.domain_age, a.young_days))
    ok = [r for r in rows if r["fetch_status"] == "ok"]
    chosen = choose(ok, a.n, a.risky_share, rng)
    dev, test, double = split(chosen, a.test_share, a.double, rng)

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    targets = {"dev": out / "labels_dev.csv", "test": out / "labels_test.csv",
               "double": out / "labels_double_check.csv"}
    if not a.overwrite:
        existing = [str(p) for p in targets.values() if p.exists()]
        if existing:
            print("Refusing to overwrite (labels may already be filled in): " + ", ".join(existing)
                  + "\nUse --out-dir for a new folder or --overwrite.", file=sys.stderr)
            return 2
    cols = _template_columns()
    _write(targets["dev"], dev, cols)
    _write(targets["test"], test, cols)
    _write(targets["double"], double, cols)
    role = {r["url"]: "dev" for r in dev} | {r["url"]: "test" for r in test}
    for r in double:
        role[r["url"]] = "dev+double"
    for r in rows:
        r["selected"] = role.get(r["url"], "")
    cand_cols = ["url", "brand", "forced", "fetch_status", "bucket", "selected", "restricted_hits", "has_terms",
                 "has_contact", "refund_text_found", "delivery_text_found", "checkout", "domain_age_days", "pages"]
    _write(out / "label_candidates.csv", rows, cand_cols)

    fetched = Counter(r["fetch_status"] for r in rows)
    print(f"\nFetched {len(ok)} of {len(rows)} candidates: {dict(fetched)}")
    print("Available per bucket:", dict(Counter(r["bucket"] for r in ok)))
    print("Chosen per bucket:   ", dict(Counter(r["bucket"] for r in chosen)))
    print(f"Wrote {len(dev)} dev, {len(test)} test, {len(double)} double-check sites to {out}")
    if len(chosen) < a.n:
        print(f"WARNING: only {len(chosen)} fetchable sites for n={a.n}; raise --pool or add URLs.")
    short = [b for b in BUCKETS[:-1] if Counter(r["bucket"] for r in chosen)[b] < max(1, round(a.n * a.risky_share))]
    if short:
        print("NOTE: few candidates for " + ", ".join(short) + ". Add known examples with --extra so every "
              "risk flag has enough positive cases to measure recall.")
    return 0


def cmd_agreement(a) -> int:
    res = agreement(_read(a.first), _read(a.second))
    print(f"Sites in both files: {res['shared_sites']}")
    for col, r in res["columns"].items():
        print(f"  {col:26} {r['agreement']:.0%} of {r['compared']}")
        for d in r["disagree"]:
            print(f"      {d}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("select", help="pick sites to label")
    s.add_argument("--file", action="append", required=True, help="CSV/TXT with URLs (repeatable)")
    s.add_argument("--extra", help="URLs that must be considered first (e.g. known risky merchants)")
    s.add_argument("--n", type=int, default=150, help="sites to label in total (default 150)")
    s.add_argument("--pool", type=int, default=450, help="random candidates to crawl (default 450)")
    s.add_argument("--max-per-brand", type=int, default=2)
    s.add_argument("--risky-share", type=float, default=0.10, help="target share per risky bucket (default 0.10)")
    s.add_argument("--test-share", type=float, default=1 / 3)
    s.add_argument("--double", type=int, default=25, help="dev sites for a second labeller (default 25)")
    s.add_argument("--domain-age", action="store_true", help="look up domain age (slower; enables young_domain)")
    s.add_argument("--young-days", type=int, default=180)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--out-dir", default=str(ROOT / "data"))
    s.add_argument("--overwrite", action="store_true", help="replace existing label files")
    g = sub.add_parser("agreement", help="compare two label files")
    g.add_argument("first")
    g.add_argument("second")
    args = ap.parse_args()
    raise SystemExit(cmd_select(args) if args.command == "select" else cmd_agreement(args))
