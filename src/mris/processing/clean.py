"""ETL step: clean pages and fill Page.text. Owner: Member 5 (cleaning) / Member 2 (transform)."""
import re
from collections import Counter

from ..schema import SiteData
from ..scraper.parser import page_description, visible_text

_RUN = 8          # this many identical words in a row on two pages = repeated menu / footer text
_PASSAGE = 350    # target characters per passage; passages are whole sentences where possible
_MIN_PIECE = 120  # do not add a trimmed passage shorter than this
_WEIGHT = {"refund": 3, "shipping": 3, "terms": 2, "contact": 1}
# Each topic counts once per passage, so repeating "refund / refunded / refunds" does not win.
_TOPICS = {name: re.compile(p, re.I) for name, p in {
    "time_limit": r"\bwithin \d+|\b\d+\s*(?:-\s*\d+\s*)?(?:business |calendar |working )?(?:days?|weeks?|months?)\b"
                  r"|\b(?:days?|weeks?|months?) (?:of|from|after) (?:purchase|delivery|receipt)",
    "process": r"\bhow (?:do i |to )(?:return|request)|\bstart a return|\breturn label|\bprepaid label|\bsteps?\b"
               r"|\breturn request|\brma\b|\bapproved in advance",
    "conditions": r"\bunworn|\bunused|\bunwashed|\bcondition\b|\boriginal packaging|\btags attached|\bfinal sale"
                  r"|\bnon-?refundable|\bexchange|\brestocking|\bre-stocking|\bstore credit|\bmerchandise credit",
    "refund": r"\brefund|\breturn(?:s|ed)?\b",
    "delivery": r"\bshipping|\bshipped|\bships\b|\bdeliver|\bpre-?orders?|\btracking",
}.items()}
# Topics that count on each page type: a refund page full of shipping times should still yield its return rules.
_PAGE_TOPICS = {
    "refund": ("time_limit", "process", "conditions", "refund"),
    "shipping": ("time_limit", "delivery"),
}
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


_SHORT_HOME = 200  # home page text shorter than this gets the page's title and description in front


def clean_site(site: SiteData) -> SiteData:
    """Fill in cleaned visible text for each page.

    A home page with almost no body text (a site built with JavaScript) starts with its title and meta description,
    so the LLM still learns what the site sells."""
    for page in site.pages:
        page.text = visible_text(page.html) if page.html else ""
        if page.page_type == "home" and page.html and len(page.text) < _SHORT_HOME:
            description = page_description(page.html)
            if description and description.lower() not in page.text.lower():
                page.text = f"{description} {page.text}".strip()
    return site


def free_raw_html(site: SiteData) -> SiteData:
    """Drop raw HTML after rules have run, so memory stays flat on large runs.
    NOTE: rules need the HTML (script/iframe signatures), so call this AFTER rule detection."""
    for page in site.pages:
        page.html = ""
    return site


def _without_repeated_text(text: str, shared: set) -> str:
    """Remove word runs that also appear on another page (menus, headers, footers)."""
    words = text.split()
    drop = [False] * len(words)
    for i in range(len(words) - _RUN + 1):
        if tuple(words[i:i + _RUN]) in shared:
            drop[i:i + _RUN] = [True] * _RUN
    return " ".join(w for w, d in zip(words, drop) if not d)


def _runs(text: str) -> set:
    words = text.split()
    return {tuple(words[i:i + _RUN]) for i in range(len(words) - _RUN + 1)}


def _passages(text: str) -> list:
    """Split text into passages of whole sentences, about _PASSAGE characters each."""
    out, current = [], ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > _PASSAGE:                 # very long "sentence" (e.g. no punctuation)
            if current:
                out.append(current)
                current = ""
            out.append(sentence[:_PASSAGE])
            sentence = sentence[_PASSAGE:]
        if current and len(current) + 1 + len(sentence) > _PASSAGE:
            out.append(current)
            current = ""
        current = (current + " " + sentence).strip()
    if current:
        out.append(current)
    return out


def _policy_passages(text: str, limit: int, page_type: str = "") -> str:
    """Keep the passages covering the most policy topics for this page type, in page order, filling the limit."""
    if len(text) <= limit:
        return text
    passages = _passages(text)
    topics = [_TOPICS[name] for name in _PAGE_TOPICS.get(page_type, _TOPICS)]
    scored = [(sum(1 for t in topics if t.search(p)), i, p) for i, p in enumerate(passages)]
    ranked = sorted((x for x in scored if x[0]), key=lambda x: (-x[0], x[1]))
    if not ranked:
        return text[:limit]
    chosen, used = {}, 0
    for _, i, p in ranked:
        room = limit - used - (5 if chosen else 0)      # 5 = " ... " between passages
        if room < _MIN_PIECE:
            break
        piece = p if len(p) <= room else p[:room]       # the last passage may be trimmed to fit
        chosen[i] = piece
        used += len(piece) + (5 if len(chosen) > 1 else 0)
    return " ... ".join(chosen[i] for i in sorted(chosen))[:limit]


def text_for_llm(site: SiteData, max_chars: int) -> str:
    """Home page start (what is sold) + the relevant passages of the other pages, within the budget."""
    pages = [p for p in site.pages if p.text]
    others = [p for p in pages if p.page_type != "home"]
    page_runs = [_runs(p.text) for p in pages]
    counts = Counter(run for runs in page_runs for run in runs)
    shared = {run for run, n in counts.items() if n > 1}

    has_shipping_page = any(p.page_type == "shipping" for p in others)
    chunks = {}
    budget = max_chars
    home = next((p for p in pages if p.page_type == "home"), None)
    if home is not None:                                 # menus here describe the catalog: keep them
        chunks[id(home)] = home.text[: max(500, max_chars // 2)]
        budget -= len(chunks[id(home)]) + len("[HOME PAGE]\n") + 2
    # Pages with small shares first, so the space they do not use goes to the policy pages.
    queue = sorted(others, key=lambda p: _WEIGHT.get(p.page_type, 1))
    for n, page in enumerate(queue):
        header = len(f"[{page.page_type.upper()} PAGE]\n") + 2
        remaining = sum(_WEIGHT.get(p.page_type, 1) for p in queue[n:])
        share = budget * _WEIGHT.get(page.page_type, 1) // max(1, remaining) - header
        text = _without_repeated_text(page.text, shared)
        if page.page_type == "refund" and not has_shipping_page:
            # "Shipping & returns" pages: keep some delivery passages too, or delivery times never reach the LLM.
            ship_share = share // 3
            chunk = _policy_passages(text, max(0, share - ship_share), "refund")
            extra = _policy_passages(text, max(0, ship_share - 5), "shipping")
            if extra and extra not in chunk:
                chunk = chunk + " ... " + extra
        else:
            chunk = _policy_passages(text, max(0, share), page.page_type)
        if chunk:
            chunks[id(page)] = chunk
            budget -= len(chunk) + header
    parts = [f"[{p.page_type.upper()} PAGE]\n{chunks[id(p)]}" for p in pages if id(p) in chunks]
    return "\n\n".join(parts)[:max_chars]
