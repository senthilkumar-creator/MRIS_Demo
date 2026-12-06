"""Build an EVIDENCE SHEET to make hand-labeling fast. It collects what a person would look at on each site and
does NOT decide anything: the label columns stay empty for you to fill in.

Usage (project folder, venv active):
    python scripts/evidence_sheet.py data/labels_testing.csv
Options:
    --out FILE      output CSV (default: <input>_evidence.csv)
    --rows A-B      only rows A to B of the data (1 = first site), for example --rows 101-150

For every site the sheet adds these columns (all start with ev_):
    ev_open             the address to open in your browser
    ev_title / ev_description    what the site says it is (to judge what it sells)
    ev_terms_links / ev_refund_links / ev_shipping_links / ev_contact_links    links found, as "text -> address"
    ev_emails / ev_phones        contact details found
    ev_refund_quotes / ev_shipping_quotes    sentences about refunds / delivery, for judging if a policy is vague
    ev_suggested_category        a HINT for the industry category number, from words in the title and description
    ev_restricted_keywords       risky words seen on the page, with counts (only a hint, not a decision)
    ev_pages_fetched    which pages the scraper could read
    ev_note             warnings, for example "page could not be read: check by hand"

How to label from the sheet (the original columns are in the same file):
    missing_terms_of_service = yes if ev_terms_links is empty and you cannot find the terms on the site, else no
    missing_contact_info     = yes if there is no email, phone, contact form or contact page, else no
    ambiguous_refund_policy  = yes if ev_refund_quotes is empty or vague (no time limit, no conditions), else no
    delayed_delivery         = yes if delivery is vague, very long or only "pre-order", else no
    restricted_goods         = yes if the site sells restricted items (firearms, vape/CBD, counterfeit...), else no
    industry_id              = the category number (see: python scripts/fill_codes.py --list); then run
                               python scripts/fill_codes.py <this file> to fill mcc and naics. ev_suggested_category
                               is only a hint made by matching words: confirm it or correct it by looking at the site.
    decision                 = HUMAN_REVIEW if any flag is yes or you are unsure, else NO_HUMAN_REVIEW
    Open the site (ev_open) whenever the evidence is empty, odd or the note says so. Put your name in reviewer.
"""
import argparse
import asyncio
import os
import re
import sys
from collections import Counter
from urllib.parse import urljoin

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("MRIS_LLM_MODE", "mock")          # no LLM is used by this script

import pandas as pd
from bs4 import BeautifulSoup
from mris.scraper.fetcher import fetch_site, make_client

LINK_PATTERNS = {
    "terms": re.compile(r"terms|conditions|legal|user[\s-]*agreement|\btos\b", re.I),
    "refund": re.compile(r"refund|return|exchange|money[\s-]*back", re.I),
    "shipping": re.compile(r"shipping|delivery|dispatch", re.I),
    "contact": re.compile(r"contact|get[\s-]*in[\s-]*touch|reach[\s-]*us|customer[\s-]*(?:service|care)|help|support", re.I),
}
RESTRICTED = ["firearm", "ammunition", "gun", "weapon", "vape", "vaping", "cbd", "cannabis", "marijuana", "tobacco", "cigar",
              "alcohol", "wine", "beer", "liquor", "adult", "porn", "counterfeit", "replica", "prescription", "pharmacy",
              "casino", "gambling", "bitcoin", "crypto", "supplement", "kratom"]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
FILE_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".woff2", ".ico")
PHONE_LABEL_RE = re.compile(r"(?:phone|tel|call|telephone)\b[^0-9+]{0,15}(\+?\d[\d\s().\-]{7,16}\d)", re.I)


# Words that suggest each category of config/industries.yaml (number -> words). Used ONLY for the hint column.
KEYWORDS = {
    1: "clothing apparel fashion dresses shirts jeans outerwear menswear womenswear clothes t-shirts hoodies swimwear lingerie streetwear merch",
    2: "shoes footwear sneakers boots sandals trainers",
    3: "jewelry jewellery watches diamonds rings necklaces bracelets earrings",
    4: "luggage handbags backpacks wallets leather-goods suitcases",
    5: "furniture sofas mattress mattresses beds bedroom furnishings wardrobes rugs",
    6: "home-decor housewares kitchenware homeware cookware bedding candles tableware",
    7: "electronics appliances televisions tvs headphones speakers cameras gadgets smartphones audio",
    8: "computers laptops pc-components software peripherals keyboards monitors",
    9: "department-store general-merchandise discount-store big-box",
    10: "marketplace classifieds classified buy-and-sell second-hand secondhand auction listings sellers resale thrift",
    11: "grocery groceries supermarket hypermarket fresh-food",
    12: "coffee tea chocolate candy snacks gourmet sweets bakery spices",
    13: "wine beer liquor whisky whiskey spirits vodka brewery",
    14: "restaurant cafe reservations dining bistro",
    15: "pizza burgers takeout fast-food donuts doughnuts sandwiches food-delivery",
    16: "pharmacy prescription medication drugstore pharmaceutical",
    17: "cosmetics makeup skincare beauty fragrance perfume haircare",
    18: "supplements vitamins protein nutrition",
    19: "eyewear glasses contact-lenses sunglasses optical",
    20: "sporting-goods sports-equipment fitness-equipment outdoor camping tents hiking cycling golf",
    21: "toys hobby board-games lego collectibles trading-cards model-kits games puzzles figures anime",
    22: "books bookstore vinyl cds magazines comics textbooks musical-instruments guitars",
    23: "office-supplies stationery ink toner cartridges",
    24: "gifts flowers florist novelties gift-baskets greeting-cards souvenirs party-supplies",
    25: "pet pets dog cat pet-food aquarium",
    26: "craft crafts sewing art-supplies knitting fabric",
    27: "hardware home-improvement tools building-materials diy power-tools paint plumbing lumber",
    28: "garden nursery plants seeds lawn",
    29: "auto-parts car-parts tires tyres car-accessories automotive",
    30: "car-dealer used-cars vehicles dealership",
    31: "auto-repair mechanic oil-change",
    32: "game-keys steam-keys digital-games mobile-games game-store",
    33: "streaming ebooks audiobooks digital-downloads",
    34: "saas software-subscription cloud-software platform api",
    35: "web-development it-services web-hosting cybersecurity",
    36: "advertising marketing-agency seo public-relations",
    37: "consulting",
    38: "law-firm attorneys lawyers legal-services",
    39: "accounting bookkeeping tax-preparation",
    40: "photography graphic-design design-studio creative-agency videography",
    41: "tutoring exam-preparation test-prep",
    42: "university college school admissions campus",
    43: "online-courses training e-learning bootcamp",
    44: "clinic dentist dental physician medical-practice",
    45: "salon spa barber nails massage",
    46: "gym fitness-club personal-training yoga",
    47: "travel-agency tours vacation-packages flights holiday-packages",
    48: "hotels accommodation lodging resorts",
    49: "tickets concerts events ticketing",
    50: "courier parcel-delivery freight logistics",
    51: "real-estate properties apartments realtor homes-for-sale",
    52: "insurance insurer coverage",
    53: "donate charity nonprofit non-profit foundation",
    54: "mobile-plans internet-service broadband telecom wireless",
    55: "subscription-box monthly-box membership",
    56: "vape e-cigarette tobacco cigars e-liquid",
    57: "firearms ammunition guns rifles shotguns weapons tactical",
    58: "cannabis cbd hemp marijuana dispensary",
    59: "casino betting sportsbook poker gambling lottery",
    60: "adult dating escorts porn xxx",
    61: "crypto bitcoin money-transfer remittance ethereum",
}
_CAT_NAMES = {}


def suggest_category(title: str, description: str, text: str) -> str:
    """A HINT only: category numbers whose words appear in the title (weight 3), description (2) or opening text (1)."""
    if not _CAT_NAMES:
        import yaml
        path = os.path.join(os.path.dirname(__file__), "..", "config", "industries.yaml")
        _CAT_NAMES.update({c["id"]: c["name"] for c in yaml.safe_load(open(path, encoding="utf-8"))["categories"]})
    zones = [(3, title.lower()), (2, description.lower()), (1, text[:1500].lower())]
    scores, hits = {}, {}
    for cat, words in KEYWORDS.items():
        for w in words.split():
            phrase = w.replace("-", "[ -]")
            for weight, zone in zones:
                if re.search(rf"(?<![a-z]){phrase}s?(?![a-z])", zone):
                    scores[cat] = scores.get(cat, 0) + weight
                    hits.setdefault(cat, []).append(w.replace("-", " "))
                    break
    ranked = sorted(((v, k) for k, v in scores.items() if v >= 2), reverse=True)
    if len(scores) >= 5 and (not ranked or ranked[0][0] < 6):
        return "9 or 10: many different product types (department store or marketplace?)"
    if not ranked:
        return "no hint: open the site"
    out = [f"{k} {_CAT_NAMES.get(k, '')} [{', '.join(hits[k][:3])}]" for v, k in ranked[:2]]
    return " ; or ".join(out)


def _short(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def read_page(page) -> dict:
    soup = BeautifulSoup(page.html or "", "lxml")
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href and not href.lower().startswith(("javascript:", "#")):
            links.append((_short(a.get_text(" ", strip=True), 50), href if href.lower().startswith(("mailto:", "tel:")) else urljoin(page.url, href)))
    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)}) or soup.find("meta", attrs={"property": "og:description"})
    html_tag = soup.find("html")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    return {"type": page.page_type, "url": page.url, "links": links, "title": title,
            "description": (meta.get("content") or "") if meta else "",
            "lang": (html_tag.get("lang") or "") if html_tag else "",
            "text": " ".join(soup.get_text(" ", strip=True).split())[:200_000]}


def link_list(pages, key: str) -> str:
    seen, out = set(), []
    for p in pages:
        for text, href in p["links"]:
            if LINK_PATTERNS[key].search(text + " " + href) and not href.lower().startswith(("mailto:", "tel:")) and href not in seen:
                seen.add(href)
                out.append(f"{text or '(no text)'} -> {_short(href, 90)}")
    return _short(" | ".join(out[:4]), 500)


def quotes(pages, first_type: str, pattern: str, prefer: str) -> str:
    ordered = sorted(pages, key=lambda p: p["type"] != first_type)           # the dedicated policy page first
    found = []
    for p in ordered:
        for s in re.split(r"(?<=[.!?])\s+", p["text"]):
            if 25 <= len(s) <= 300 and re.search(pattern, s, re.I) and s not in found:
                found.append(s)
        if len(found) >= 8:
            break
    found.sort(key=lambda s: not re.search(prefer, s, re.I))                 # sentences with times or numbers first
    return _short(" || ".join(_short(s, 250) for s in found[:2]), 520)


def build_row(row: dict, site, home_open: str) -> dict:
    row.setdefault("industry_id", "")              # for scripts/fill_codes.py: type the category number here
    pages = [read_page(p) for p in site.pages]
    n_links = sum(len(p["links"]) for p in pages)
    emails, phones = [], []
    for p in pages:
        for _, href in p["links"]:
            if href.lower().startswith("mailto:"):
                emails.append(href[7:].split("?")[0])
            elif href.lower().startswith("tel:"):
                phones.append(href[4:])
        emails += [e for e in EMAIL_RE.findall(p["text"]) if not e.lower().endswith(FILE_ENDINGS)]
        phones += [m.strip() for m in PHONE_LABEL_RE.findall(p["text"])]
    home = pages[0] if pages else {"title": "", "description": "", "lang": "", "text": ""}
    words = Counter()
    for w in RESTRICTED:
        words[w] = len(re.findall(rf"\b{w}", " ".join([home["title"], home["description"], home["text"]]).lower()))
    status = site.status.value
    notes = []
    if status != "ok":
        notes.append(f"Page could not be read properly ({status}{': ' + str(site.error) if site.error else ''}): check the site by hand.")
    elif n_links < 8:
        notes.append("Very few links found: the page may be built with JavaScript. Check the site by hand.")
    lang = (home["lang"] or "").lower()
    if lang and not lang.startswith(("en", "fr")):
        notes.append(f"Page language: {lang}. Use your browser's translate if you need it.")
    row.update(
        ev_open=home_open, ev_title=_short(home["title"], 120), ev_description=_short(home["description"], 250),
        ev_terms_links=link_list(pages, "terms"), ev_refund_links=link_list(pages, "refund"),
        ev_shipping_links=link_list(pages, "shipping"), ev_contact_links=link_list(pages, "contact"),
        ev_emails=" | ".join(list(dict.fromkeys(emails))[:4]), ev_phones=" | ".join(list(dict.fromkeys(phones))[:3]),
        ev_refund_quotes=quotes(pages, "refund", r"refund|return|money[\s-]*back|exchange", r"\bdays?\b|\d"),
        ev_shipping_quotes=quotes(pages, "shipping", r"ship|deliver|dispatch|arrive|transit", r"\bdays?\b|week|business|\d"),
        ev_suggested_category=suggest_category(home["title"], home["description"], home["text"]),
        ev_restricted_keywords=", ".join(f"{w}({c})" for w, c in words.most_common(5) if c),
        ev_pages_fetched=", ".join(f"{p['type']}" for p in pages) or "none", ev_note=" ".join(notes))
    return row


async def gather(urls):
    sem = asyncio.Semaphore(8)
    async with make_client() as web:
        async def one(i, u):
            async with sem:
                return await fetch_site(web, i, u)
        return await asyncio.gather(*[one(i, u) for i, u in enumerate(urls)])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--out")
    ap.add_argument("--rows")
    a = ap.parse_args()
    df = pd.read_csv(a.csv, dtype=str).fillna("")
    if a.rows:
        lo, hi = (int(x) for x in a.rows.split("-"))
        df = df.iloc[lo - 1: hi]
    urls = df["url"].tolist()
    print(f"Reading {len(urls)} sites (about 1 to 5 minutes)...", flush=True)
    sites = asyncio.run(gather(urls))
    rows = []
    for (_, r), site in zip(df.iterrows(), sites):
        u = r["url"].strip()
        rows.append(build_row(dict(r), site, u if "://" in u else "https://" + u))
    out = a.out or a.csv.replace(".csv", "") + "_evidence.csv"
    pd.DataFrame(rows).to_csv(out, index=False)
    bad = sum(1 for s in sites if s.status.value != "ok")
    print(f"Wrote {out} ({len(rows)} sites; {bad} could not be read properly and need a manual look).")
    print("Open it in Excel, fill the original label columns using the ev_ columns, and put your name in reviewer.")


if __name__ == "__main__":
    main()
