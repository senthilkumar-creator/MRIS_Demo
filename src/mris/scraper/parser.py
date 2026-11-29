"""URL hygiene, merchant-page link discovery and HTML extraction."""
from __future__ import annotations

import re
from typing import Dict, List
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

PAGE_KEYWORDS: Dict[str, List[str]] = {
    "terms": ["terms of service", "terms and conditions", "terms & conditions", "terms-of-service", "/terms", "tos"],
    "refund": ["refund", "return policy", "returns", "exchange"],
    "shipping": ["shipping", "delivery"],
    "contact": ["contact", "contact-us", "about us", "support"],
    "checkout": ["checkout", "/cart", "basket"],
}

# Link text that names a dedicated policy page; ranks above a keyword that appears only in the URL.
STRONG_LINK_TEXT: Dict[str, List[str]] = {
    "terms": ["terms of service", "terms of use", "terms and conditions", "terms & conditions"],
    "refund": ["return policy", "returns policy", "refund policy", "return & refund", "returns & refunds"],
    "shipping": ["shipping policy", "delivery policy", "shipping information", "delivery information"],
    "contact": ["contact us"],
}


def normalize_url(url: str) -> str:
    """Use HTTPS when omitted, remove fragments; keep paths and query strings."""
    value = (url or "").strip()
    if not value:
        return ""
    if "://" not in value and not value.startswith(("//", "mailto:", "javascript:", "data:", "file:")):
        value = "https://" + value
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, parts.query, ""))
    except ValueError:
        return ""


def get_domain(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host.removeprefix("www.")


def is_valid_url(url: str) -> bool:
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        port = p.port  # reject malformed ports
        return bool(
            p.scheme in ("http", "https")
            and host
            and ("." in host or host == "localhost")
            and not p.username and not p.password
            and not any(x.isspace() for x in url)
            and (port is None or 0 < port <= 65535)
        )
    except ValueError:
        return False


def _has_word(word: str, text: str) -> bool:
    """Whole-word match, so "Gift Baskets" is not a basket (checkout) link and "Photos" is not "tos"."""
    return re.search(r"(?<![a-z0-9])" + re.escape(word.strip("/")) + r"(?![a-z0-9])", text) is not None


def _link_score(kind: str, text: str, href: str) -> float:
    """How well one link fits a page type: 0 = not at all."""
    text, href = text.lower(), href.lower()
    words = PAGE_KEYWORDS[kind]
    if any(phrase in text for phrase in STRONG_LINK_TEXT.get(kind, [])):
        score = 3.0                                    # e.g. link text "Return Policy"
    elif any(_has_word(word, text) for word in words):
        score = 2.0                                    # keyword in the visible link text (whole words only)
    elif any(word in href for word in words):
        score = 1.0                                    # keyword only in the URL
    else:
        return 0.0
    label = text + " " + href
    # A page about several topics ("shipping and returns") is a weaker match than a dedicated page.
    if any(other != kind and any(word in label for word in other_words)
           for other, other_words in PAGE_KEYWORDS.items()):
        score -= 0.5
    return score


def find_page_links(html: str, base_url: str, max_per_type: int = 1) -> Dict[str, List[str]]:
    """Discover only same-host public policy, contact and checkout links.

    Every link is scored for every page type and the best-scoring links win, so a dedicated
    "Return Policy" link beats a "Shipping and returns" link that happens to appear first.
    Each URL is used for one page type only, so no page is fetched twice.
    """
    soup = BeautifulSoup(html, "lxml")
    base_host = (urlsplit(base_url).hostname or "").lower()
    scores: Dict[str, Dict[str, float]] = {kind: {} for kind in PAGE_KEYWORDS}
    order: Dict[str, int] = {}                         # first position on the page, to break ties
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:", "data:", "#")):
            continue
        absolute = normalize_url(urljoin(base_url, href))
        if not is_valid_url(absolute) or (urlsplit(absolute).hostname or "").lower() != base_host:
            continue
        order.setdefault(absolute, len(order))
        text = anchor.get_text(" ", strip=True)
        for kind in PAGE_KEYWORDS:
            score = _link_score(kind, text, href)
            if score > scores[kind].get(absolute, 0.0):   # the same URL may appear with better link text
                scores[kind][absolute] = score

    # Give each URL to the page type it fits best; kinds earlier in PAGE_KEYWORDS win ties.
    best_kind: Dict[str, str] = {}
    for kind in PAGE_KEYWORDS:
        for url, score in scores[kind].items():
            if url not in best_kind or score > scores[best_kind[url]][url]:
                best_kind[url] = kind

    ranked = {kind: sorted(scores[kind], key=lambda url: (-scores[kind][url], order[url])) for kind in PAGE_KEYWORDS}
    found: Dict[str, List[str]] = {}
    for kind in PAGE_KEYWORDS:                         # first pass: links that fit this kind best
        picks = [url for url in ranked[kind] if best_kind[url] == kind][:max_per_type]
        if picks:
            found[kind] = picks
    taken = {url for urls in found.values() for url in urls}
    for kind in PAGE_KEYWORDS:                         # second pass: fill empty slots with unused links
        if kind not in found:
            picks = [url for url in ranked[kind] if url not in taken][:max_per_type]
            if picks:
                found[kind] = picks
                taken.update(picks)
    return found


def visible_text(html: str) -> str:
    """Remove scripts, navigation and non-visible content while preserving copy."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "template", "head"]):
        tag.decompose()
    for tag in soup.select('[hidden], [aria-hidden="true"], [style*="display:none"], [style*="display: none"]'):
        tag.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())
