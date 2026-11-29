"""Rule half of the hybrid restricted-goods check. Owner: Member 4.

Searches the visible text of EVERY crawled page (not only the extract sent to the LLM) for the keywords in
config/restricted_goods.yaml and keeps a short snippet around each match. The snippets go to the LLM, which
decides whether the site actually SELLS those products ("we do not sell vapes" or "beware of counterfeits" are
matches too). See llm/judgements.py for how the two halves are combined.
"""
import re
from functools import lru_cache
from typing import Dict, List

import yaml

from ..config import ROOT
from ..schema import RestrictedHit, SiteData

SNIPPET_CHARS = 70          # characters kept on each side of a match
MAX_SNIPPETS_PER_CATEGORY = 3
MAX_SNIPPETS = 8            # keeps the prompt short when a page repeats a word many times


@lru_cache(maxsize=1)
def restricted_categories() -> Dict[str, dict]:
    with open(ROOT / "config" / "restricted_goods.yaml", encoding="utf-8") as f:
        return {c["id"]: c for c in yaml.safe_load(f)["categories"]}


@lru_cache(maxsize=1)
def _patterns() -> Dict[str, re.Pattern]:
    out = {}
    for cid, c in restricted_categories().items():
        words = sorted((re.escape(k.lower()) for k in c["keywords"]), key=len, reverse=True)
        out[cid] = re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")s?(?![a-z0-9])", re.I)
    return out


def find_restricted_hits(site: SiteData) -> List[RestrictedHit]:
    """One hit per category with the match count and up to 3 snippets, in config order."""
    hits = []
    total_snippets = 0
    for cid, pattern in _patterns().items():
        count, snippets, keywords, pages = 0, [], [], []
        for page in site.pages:
            text = page.text or ""
            for m in pattern.finditer(text):
                count += 1
                word = m.group(0).lower()
                if word not in keywords:
                    keywords.append(word)
                if page.page_type not in pages:
                    pages.append(page.page_type)
                if len(snippets) < MAX_SNIPPETS_PER_CATEGORY and total_snippets < MAX_SNIPPETS:
                    a, b = max(0, m.start() - SNIPPET_CHARS), min(len(text), m.end() + SNIPPET_CHARS)
                    snippet = " ".join(text[a:b].split())
                    if snippet not in snippets:
                        snippets.append(snippet)
                        total_snippets += 1
        if count:
            hits.append(RestrictedHit(category=cid, count=count, keywords=keywords[:5], pages=pages,
                                      snippets=snippets))
    return hits


def hits_for_prompt(hits: List[RestrictedHit]) -> str:
    """The block added to the prompt, before the website text ("" when there are no hits)."""
    if not hits:
        return ""
    lines = ["Keyword matches elsewhere on the site (decide whether the site SELLS these; a mention, a ban or a "
             "warning is not a sale):"]
    for h in hits:
        for s in h.snippets:
            lines.append(f"- [{h.category}] \"{s}\"")
    return "\n".join(lines)
