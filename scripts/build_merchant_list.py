"""Build a list of English-language online shops for the large MRIS run, from a public research dataset.

Source: Web Data Commons, schema.org Product subset, October 2024 Common Crawl (University of Mannheim, published for
research purposes): https://webdatacommons.org/structureddata/2024-12/stats/schema_org_subsets.html
Download Product_domain_stats.csv (445 MB) to output/merchant_list/ first.

Usage (project folder):
    python scripts/build_merchant_list.py filter              # candidates: 20+ products with prices
    python scripts/build_merchant_list.py check --target 11000  # open each home page once; stop and resume at any time
    python scripts/build_merchant_list.py check --others-only --target 6600   # only shops that are not on Shopify
    python scripts/build_merchant_list.py export --size 10000 --shopify-share 0.4   # list, spares and details

Why --others-only: 80% of the Shopify sites pass this check but only 12% of the others, so a plain random list is 83%
Shopify. Shopify sites are then skipped without a visit, and the export mixes both groups in the share asked for.

A site is kept if its home page can be read by the MRIS crawler (robots.txt respected), looks like a shop and is in
English. Shopify limits the requests of one visitor across all its shops: at the first refusal (HTTP 429) the script
pauses all Shopify visits, then continues more slowly. Refused sites are retried, not rejected.
No LLM is used. Everything stays in output/ (ignored by git).
"""
import argparse
import ast
import asyncio
import collections
import csv
import json
import os
import random
import re
import socket
import subprocess
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning  # noqa: E402

from mris.config import get_config  # noqa: E402
from mris.cpu import run_cpu  # noqa: E402
from mris.scraper.fetcher import fetch_site, make_client  # noqa: E402
from mris.scraper.parser import get_domain  # noqa: E402
from mris.scraper.policy import CrawlPolicy  # noqa: E402

OUT = ROOT / "output" / "merchant_list"
STATS, CANDIDATES, CHECKED = OUT / "Product_domain_stats.csv", OUT / "candidates.csv", OUT / "checked.jsonl"
BENCHMARK = ROOT / "data" / "List_100SItes_ManualData.csv"
TLDS = (".com", ".ca", ".us", ".shop", ".store")
MIN_PRODUCTS, MIN_OFFERS, SEED = 20, 0.5, 407
MAX_TRIES = 3
PART = 3000     # a fresh process after this many checks: one long process became slow and timed out after 90 minutes
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
SHOPIFY_NETWORK = "23.227.38."     # all Shopify shops share these addresses

PLATFORMS = {"shopify": r"cdn\.shopify\.com|shopify-digital-wallet", "woocommerce": r"woocommerce",
             "bigcommerce": r"cdn\d*\.bigcommerce\.com", "magento": r"Magento_|mage/cookies|/skin/frontend/|x-magento",
             "prestashop": r"var prestashop|/modules/ps_",
             "squarespace": r"static1?\.squarespace\.com|squarespace-cdn", "wix": r"static\.wixstatic\.com|static\.parastorage\.com",
             "opencart": r"route=product|opencart"}
CART = re.compile(r"add[ -]to[ -](?:cart|bag|basket)|(?:shopping|view|your|my) (?:cart|bag|basket)|\bcheckout\b", re.I)
CART_LINK = re.compile(r"/(?:cart|basket|bag|checkout|shopping-?cart)(?:[/?.#\s]|$)", re.I)
PRICE = re.compile(r"(?:[$£€₹]|\b(?:USD|CAD|GBP|EUR|AUD)\b)\s?\d|\d\s?(?:[$£€₹]|(?:USD|CAD|GBP|EUR|AUD)\b)")
CLOSED = re.compile(r"domain (?:is|may be) for sale|buy this domain|this store is unavailable|store is (?:currently )?closed"
                    r"|opening soon|account suspended|under construction|parked free", re.I)
# Expired shop domains taken over by gambling spam, and redirects to a marketplace or social page instead of a shop.
SPAM = re.compile(r"togel|gacor|slot online|situs judi|bandar (?:slot|judi)|toto slot", re.I)
NOT_OWN_SITE = ("amazon.com", "ebay.com", "etsy.com", "facebook.com", "instagram.com", "godaddy.com", "hugedomains.com",
                "dan.com", "afternic.com", "sedo.com", "google.com", "linktr.ee", "shopify.com", "walmart.com")
ENGLISH = frozenset("the and of to in for with your our you is are on we from this all by at or be have us it "
                    "free shop new more about contact shipping search home".split())


def base(url: str) -> str:
    d = get_domain(url).lower()
    return d[4:] if d.startswith("www.") else d


def classify(html: str) -> dict:
    """Shop and language signs of one home page. Runs in a worker process."""
    soup = BeautifulSoup(html, "lxml")
    lang = str(soup.html.get("lang") or "").lower() if soup.html else ""
    title = " ".join(soup.title.get_text().split())[:100] if soup.title else ""
    links = " ".join(str(a["href"]) for a in soup.find_all("a", href=True))
    platform = next((p for p, rx in PLATFORMS.items() if re.search(rx, html, re.I)), "")
    for el in soup(["script", "style", "noscript", "template"]):
        el.decompose()
    text = " ".join(soup.get_text(" ").split())[:60000]
    words = re.findall(r"[^\W\d_]+", text.lower())
    share = sum(w in ENGLISH for w in words) / len(words) if words else 0.0
    ascii_share = sum(w.isascii() for w in words) / len(words) if words else 0.0
    english = len(words) >= 40 and ascii_share >= 0.9 and share >= (0.04 if lang.startswith("en") else 0.08) \
        and (not lang or lang.startswith("en"))
    cart = bool(CART.search(text) or CART_LINK.search(links))
    shop = cart and bool(platform or PRICE.search(text))
    closed = bool(CLOSED.search(title + " " + text[:1500])) and len(words) < 300
    return {"lang": lang, "title": title, "platform": platform, "words": len(words), "english_share": round(share, 3),
            "english": english, "shop": shop, "closed": closed, "spam": bool(SPAM.search(title + " " + text[:5000]))}


def benchmark_domains() -> set:
    return {base("https://" + re.sub(r"^https?://", "", r["url"])) for r in
            csv.DictReader(open(BENCHMARK, encoding="utf-8-sig"))}


def filter_candidates() -> None:
    skip = benchmark_domains()
    total, kept = 0, {}
    with open(STATS, encoding="utf-8", errors="replace") as f:
        next(f)
        for line in f:
            total += 1
            p = line.rstrip("\n").split("\t")
            if len(p) != 4 or not p[0].endswith(TLDS) or not p[2].isdigit() or int(p[2]) < MIN_PRODUCTS:
                continue
            try:
                offers = ast.literal_eval(p[3]).get("offers", 0)
            except (ValueError, SyntaxError):
                continue
            if offers >= MIN_OFFERS and p[0] not in skip:
                kept[p[0]] = int(p[2])
    order = sorted(kept)
    random.Random(SEED).shuffle(order)
    with open(CANDIDATES, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["domain", "products_2024"])
        w.writerows((d, kept[d]) for d in order)
    print(f"{total:,} sites in the dataset, {len(order):,} candidates (random order, seed {SEED}); "
          f"{len(skip)} benchmark sites excluded")


def load_checked() -> dict:
    """{domain: last result}; a half-written last line (stopped run) is ignored."""
    out = {}
    if CHECKED.exists():
        for line in CHECKED.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            out[r["domain"]] = r
    return out


async def on_shopify(domain: str) -> bool:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return any(a[4][0].startswith(SHOPIFY_NETWORK) for a in found)


async def look(client, domain: str, products: int) -> dict:
    """Open one home page (after robots.txt) and classify it."""
    row = {"domain": domain, "products_2024": products}
    try:
        site = await asyncio.wait_for(fetch_site(client, 0, "https://" + domain, CrawlPolicy()), timeout=45)
    except asyncio.TimeoutError:
        return {**row, "result": "timeout"}
    if "HTTP 429" in (site.error or ""):
        return {**row, "result": "too_many_requests"}
    if site.status.value != "ok" or not site.pages:
        return {**row, "result": site.status.value, "error": (site.error or "")[:150]}
    page = site.pages[0]
    info = await run_cpu(classify, page.html)
    final = base(page.url)
    if final in NOT_OWN_SITE or final.endswith(tuple("." + d for d in NOT_OWN_SITE)):
        info["spam"] = True
    if re.search(r"/password/?$", page.url):      # Shopify shop that is not open
        info["closed"] = True
    result = ("closed" if info["closed"] else "spam_or_redirect" if info["spam"] else "not_a_shop" if not info["shop"]
              else "not_english" if not info["english"] else "keep")
    return {**row, "result": result, "final": final, **info}


def kept_rows(checked: dict) -> list:
    """Accepted sites in candidate order, one per final domain (several domains can lead to the same shop)."""
    seen, rows = benchmark_domains(), []
    for r in checked.values():
        if r["result"] == "keep" and r["final"] not in seen:
            seen.add(r["final"])
            rows.append(r)
    return rows


async def check(target: int, limit: int | None, rate: float, shopify_rate: float,
                others_only: bool = False) -> bool:
    """True when the target is reached. Two queues in candidate order: Shopify shops slowly, all other sites faster.
    The queues are short, so the fast one waits for the slow one and the natural share of Shopify shops is kept."""
    get_config()["fetch"].update(max_pages_per_site=1, extra_pages_per_site=0, guess_policy_paths=0, retries=0,
                                 max_concurrent_sites=40)
    cand = [(r["domain"], int(r["products_2024"])) for r in csv.DictReader(open(CANDIDATES, encoding="utf-8"))]
    products, checked = dict(cand), load_checked()
    todo = [d for d, _ in cand if d not in checked or checked[d]["result"] == "too_many_requests"
            or (not others_only and checked[d]["result"] == "skipped_shopify")][:limit]
    def counts(r: dict) -> bool:
        return r["result"] == "keep" and not (others_only and r["platform"] == "shopify")

    kept = {r["final"] for r in kept_rows(checked) if counts(r)}
    bench = benchmark_domains()
    queues = {True: asyncio.Queue(150), False: asyncio.Queue(150)}
    stop, start, done, timeouts, tasks = asyncio.Event(), time.time(), 0, 0, set()
    pace = {"rate": shopify_rate, "until": 0.0, "pause": 0, "ok": 0, "refusals": 0}
    log = open(CHECKED, "a", encoding="utf-8")

    def save(r: dict) -> None:
        nonlocal done, timeouts
        done += 1
        timeouts += r["result"] == "timeout"
        checked[r["domain"]] = r
        log.write(json.dumps(r, ensure_ascii=False) + "\n")
        log.flush()
        if counts(r) and r["final"] not in bench:
            kept.add(r["final"])
            if len(kept) >= target:
                stop.set()

    async def visit(client, domain: str, shopify: bool) -> None:
        for attempt in range(MAX_TRIES if shopify else 1):
            while shopify and time.time() < pace["until"]:      # Shopify refused: no visits until the pause is over
                await asyncio.sleep(1 + random.random() * 10)
            if stop.is_set():
                return
            r = await look(client, domain, products[domain])
            if not shopify or r["result"] != "too_many_requests":
                break
            if time.time() >= pace["until"]:                    # first refusal: pause, then continue more slowly
                pace["pause"] = min(900, max(120, pace["pause"] * 2))
                pace.update(until=time.time() + pace["pause"], rate=max(0.2, pace["rate"] * 0.85), ok=0)
                pace["refusals"] += 1
        else:
            return                                              # still refused: stays open for the next start
        if shopify and r["result"] != "too_many_requests":
            pace["ok"] += 1
            if pace["ok"] % 200 == 0:                           # long quiet stretch
                pace.update(pause=0, rate=min(shopify_rate, pace["rate"] * 1.05))
        save(r)

    async def sort_out() -> None:
        for i in range(0, len(todo), 40):
            part = todo[i:i + 40]
            for d, s in zip(part, await asyncio.gather(*(on_shopify(d) for d in part))):
                if s and others_only:
                    save({"domain": d, "products_2024": products[d], "result": "skipped_shopify"})
                else:
                    await queues[s].put(d)
        for q in queues.values():
            await q.put(None)

    async def lane(client, shopify: bool) -> None:
        while (domain := await queues[shopify].get()) is not None:
            while shopify and time.time() < pace["until"]:
                await asyncio.sleep(1)
            while len(tasks) >= 80:
                await asyncio.sleep(0.2)
            t = asyncio.create_task(visit(client, domain, shopify))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
            await asyncio.sleep(1 / (pace["rate"] if shopify else rate))

    async def report() -> None:
        last = time.time()
        while True:
            await asyncio.sleep(60)
            late, last = time.time() - last - 60, time.time()
            wait = max(0, pace["until"] - time.time())
            print(f"{time.strftime('%H:%M:%S')} checked {len(checked):,}, kept {len(kept):,}/{target:,}, "
                  f"{done / (time.time() - start):.1f} sites/s, Shopify pace {pace['rate']:.2f}/s, "
                  f"refusals {pace['refusals']}, timeouts {timeouts / max(done, 1):.0%}, late {late:.1f} s, "
                  f"open {len(tasks)}/{len(client._transport._pool.connections)}"
                  + (f", Shopify paused {wait:.0f} s" if wait else ""), flush=True)

    async with make_client() as client:
        work = asyncio.gather(sort_out(), lane(client, True), lane(client, False))
        reporter, stopper = asyncio.create_task(report()), asyncio.create_task(stop.wait())
        await asyncio.wait({work, stopper}, return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            work.result()
        work.cancel()
        await asyncio.gather(*list(tasks), return_exceptions=True)
        reporter.cancel()
        stopper.cancel()
    log.close()
    print(f"checked {len(checked):,}, kept {len(kept):,}; results:",
          dict(collections.Counter(r["result"] for r in checked.values()).most_common()), flush=True)
    return len(kept) >= target


def export(size: int, shopify_share: float | None) -> None:
    rows = kept_rows(load_checked())
    if len(rows) < size:
        raise SystemExit(f"only {len(rows)} sites so far, {size} needed: run 'check' longer")
    random.Random(SEED).shuffle(rows)
    if shopify_share is not None:
        shopify, others = [r for r in rows if r["platform"] == "shopify"], [r for r in rows if r["platform"] != "shopify"]
        n, spare = round(size * shopify_share), size // 10
        m = round(spare * shopify_share)
        if len(shopify) < n or len(others) < size - n:
            raise SystemExit(f"{len(shopify)} Shopify shops and {len(others)} others: need {n} and {size - n}")
        main_part, extra = shopify[:n] + others[:size - n], shopify[n:n + m] + others[size - n:size - n + spare - m]
        random.Random(SEED).shuffle(main_part)
        random.Random(SEED).shuffle(extra)
        rows = main_part + extra
    for name, part in ((f"merchants_{size}.csv", rows[:size]), ("merchants_spare.csv", rows[size:])):
        with open(OUT / name, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["url"])
            w.writerows(["https://" + r["final"]] for r in part)
        print(f"{name}: {len(part)} sites")
    cols = ["final", "domain", "title", "platform", "lang", "products_2024"]
    with open(OUT / "merchants_details.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print("platforms:", dict(collections.Counter(r["platform"] or "other" for r in rows[:size]).most_common()))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["filter", "check", "export"])
    ap.add_argument("--target", type=int, default=11000)
    ap.add_argument("--limit", type=int, help="stop after about this many checks (for a quick try)")
    ap.add_argument("--rate", type=float, default=5.0, help="sites started per second (not Shopify)")
    ap.add_argument("--shopify-rate", type=float, default=0.8, help="Shopify shops started per second")
    ap.add_argument("--others-only", action="store_true", help="check: skip Shopify shops; the target counts others")
    ap.add_argument("--shopify-share", type=float, help="export: share of Shopify shops, for example 0.4")
    ap.add_argument("--size", type=int, default=10000)
    a = ap.parse_args()
    if a.step == "filter":
        filter_candidates()
    elif a.step == "check":
        if a.limit:
            raise SystemExit(0 if asyncio.run(check(a.target, a.limit, a.rate, a.shopify_rate, a.others_only)) else 3)
        while True:
            code = subprocess.call([sys.executable, __file__, "check", "--limit", str(PART), "--target", str(a.target),
                                    "--rate", str(a.rate), "--shopify-rate", str(a.shopify_rate)]
                                   + (["--others-only"] if a.others_only else []))
            if code != 3:               # 0 = target reached, 3 = more to do, anything else = error
                raise SystemExit(code)
    else:
        export(a.size, a.shopify_share)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
