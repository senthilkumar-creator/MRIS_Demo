"""URL hygiene, merchant-page link discovery and HTML extraction."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Set
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, SoupStrainer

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


def site_roots(*urls: str) -> Set[str]:
    """The merchant's site names (host without "www."), from the URL given and the home page it redirected to."""
    return {d for d in (get_domain(u) for u in urls) if d}


def on_site(url: str, roots: Iterable[str]) -> bool:
    """True if the URL is on the merchant's site: the same host with or without "www.", or a subdomain of it
    such as help.example.com. A root is a full host name, never a bare suffix such as co.uk."""
    host = get_domain(url)
    return bool(host) and any(host == r or host.endswith("." + r) for r in roots)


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


def find_page_links(html: str, base_url: str, max_per_type: int = 1,
                    roots: Optional[Iterable[str]] = None) -> Dict[str, List[str]]:
    """Discover only same-site public policy, contact and checkout links.

    roots: the merchant's site names (see site_roots); default: the base URL's host without "www.".
    Links to the same host with or without "www." and to its subdomains (help., support.) count as same-site.

    Every link is scored for every page type and the best-scoring links win, so a dedicated
    "Return Policy" link beats a "Shipping and returns" link that happens to appear first.
    Each URL is used for one page type only, so no page is fetched twice.
    """
    soup = BeautifulSoup(html, "lxml", parse_only=SoupStrainer("a"))   # only links are needed: much faster
    roots = set(roots) if roots else site_roots(base_url)
    scores: Dict[str, Dict[str, float]] = {kind: {} for kind in PAGE_KEYWORDS}
    order: Dict[str, int] = {}                         # first position on the page, to break ties
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:", "data:", "#")):
            continue
        absolute = normalize_url(urljoin(base_url, href))
        if not is_valid_url(absolute) or not on_site(absolute, roots):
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


# Paths commonly used for policy pages, most common first; tried only for page types no link led to.
COMMON_PATHS: Dict[str, List[str]] = {
    "terms": ["/terms", "/terms-of-service", "/policies/terms-of-service"],
    "refund": ["/returns", "/policies/refund-policy", "/return-policy"],
    "shipping": ["/shipping", "/policies/shipping-policy"],
    "contact": ["/contact-us", "/contact"],
}
# Words the title or main heading of a dedicated page contains.
HEADING_WORDS: Dict[str, List[str]] = {
    "terms": ["terms", "conditions"],
    "refund": ["return", "refund"],
    "shipping": ["shipping", "delivery"],
    "contact": ["contact"],
}


def heading_names(html: str, kind: str) -> bool:
    """True if the page's <title> or <h1> names the page type ("Terms of Service", "Contact Us"). Used for pages
    found by guessing a path: many sites answer every path with their home page or an app shell."""
    soup = BeautifulSoup(html, "lxml", parse_only=SoupStrainer(["title", "h1"]))
    heads = [t.get_text(" ", strip=True) for t in soup.find_all(["title", "h1"], limit=4)]
    label = " ".join(heads).lower()
    return any(_has_word(word, label) or word + "s" in label for word in HEADING_WORDS.get(kind, []))


def _is_hidden(tag) -> bool:
    style = tag.get("style") or ""
    return (tag.has_attr("hidden") or tag.get("aria-hidden") == "true"
            or "display:none" in style or "display: none" in style)


def visible_text(html: str) -> str:
    """Remove scripts, navigation and non-visible content while preserving copy."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "template", "head"]):
        tag.decompose()
    for tag in soup.find_all(_is_hidden):    # same as the CSS selector [hidden], [aria-hidden="true"], [style*=...]
        tag.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())


_DESCRIPTION_META = ("description", "og:description")


def page_description(html: str) -> str:
    """The page's <title> and meta description ("Title. Description"), or "".

    Sites built with JavaScript often send no readable body text, but their HTML head still says what they sell
    (goapotik.com: an online pharmacy selling prescription medicines)."""
    soup = BeautifulSoup(html, "lxml", parse_only=SoupStrainer(["title", "meta"]))
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    description = ""
    for meta in soup.find_all("meta"):
        name = (meta.get("name") or meta.get("property") or "").lower()
        if name in _DESCRIPTION_META and (meta.get("content") or "").strip():
            description = meta["content"]
            break
    parts = [" ".join(p.split()) for p in (title, description)]
    parts = [p for p in parts if p]
    if len(parts) == 2 and parts[0].lower() in parts[1].lower():
        parts = parts[1:]                    # the description already repeats the title
    return ". ".join(parts)


def readable_chars(html: str) -> int:
    """Characters of visible body text (navigation, footer and scripts left out)."""
    return len(visible_text(html)) if html else 0
