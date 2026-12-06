"""Runs the LLM on one site and validates the answer. Owner: Member 4 (validation, retries)."""
import asyncio
import json
import re
from typing import Iterable, List, Optional

import httpx
from pydantic import ValidationError

from ..config import get_config
from ..industries import get_category, industry_for_mcc, other_id
from ..processing.clean import text_for_llm
from ..schema import DeliveryFacts, FieldJudgement, LLMResult, RefundFacts, RuleResult, SiteData
from .client import LLMError, chat_json
from . import cache
from .confidence import score_confidence
from .judgements import apply_checks
from ..rules.restricted import hits_for_prompt, restricted_categories
from .prompts import ALL_FIELDS, build_messages


def fields_to_ask(rules: Optional[RuleResult]) -> List[str]:
    """Ask the model only what the rules cannot settle."""
    fields = ["industry", "product_match", "restricted"]
    if rules is None or rules.refund_text_found:      # no refund text at all = rules already know (flag raised)
        fields.append("refund")
    if rules is None or rules.delivery_text_found:
        fields.append("delivery")
    return [f for f in ALL_FIELDS if f in fields]


def _num(v) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


def _bool(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, str):
        return {"true": True, "false": False}.get(v.strip().lower())
    return None


def _int(v) -> Optional[int]:
    """A day count from the model: whole number 0..3650, else None ("30", 30.0 and "30 days" are accepted)."""
    if isinstance(v, bool) or v is None:
        return None
    m = re.match(r"\s*(\d{1,4})", str(v))
    n = int(m.group(1)) if m else None
    return n if n is not None and n <= 3650 else None


def _text(v, limit: int = 300) -> str:
    return " ".join(str(v).split())[:limit] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _text_list(v, limit: int = 3) -> List[str]:
    return [t for t in (_text(x, 60) for x in v[:limit])] if isinstance(v, list) else []


def parse_llm_json(raw: str, asked: Optional[Iterable[str]] = None) -> LLMResult:
    """Parse the model's short answer into LLMResult. Raises ValueError if it is not a JSON object."""
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    d = json.loads(raw)
    if not isinstance(d, dict):
        raise ValueError("LLM answer is not a JSON object")
    asked = list(asked) if asked is not None else list(ALL_FIELDS)
    cat = get_category(d.get("industry_id"))
    if cat is None:                                    # missing or invalid number -> "Other or unclear", no confidence
        cat, ind_conf = get_category(other_id()), 0.0
    else:
        ind_conf = _num(d.get("industry_conf"))
    # Confidence keys the model left out (they count as 0, which sends the site to review): say so.
    conf_keys = {"industry": "industry_conf", "product_match": "product_conf", "refund": "refund_conf",
                 "delivery": "delivery_conf", "restricted": "restricted_conf"}
    notes = [f"{f}: model left out {k}" for f, k in conf_keys.items() if f in asked and k not in d]
    alt = get_category(d.get("industry_alt_id"))
    if alt is not None and alt["id"] in (cat["id"], other_id()):
        alt = None
    return LLMResult(
        industry_alt_id=alt["id"] if alt else None, industry_alt=alt["name"] if alt else "",
        industry_evidence=_text(d.get("industry_evidence"), 120),
        off_category_products=[t for t in _text_list(d.get("off_category_products")) if t],
        restricted_categories=[c for c in (_text(x, 30).lower() for x in (d.get("restricted_categories") or [])
                                           if isinstance(d.get("restricted_categories"), list))
                               if c in restricted_categories()][:5],
        refund_facts=RefundFacts(window_days=_int(d.get("refund_window_days")),
                                 process_stated=_bool(d.get("refund_process_stated")),
                                 discretionary=_bool(d.get("refund_discretionary")),
                                 final_sale=_bool(d.get("refund_final_sale")),
                                 contradiction=_bool(d.get("refund_contradiction"))),
        delivery_facts=DeliveryFacts(days_max=_int(d.get("delivery_days_max")), preorder=_bool(d.get("preorder")),
                                     preorder_dates_given=_bool(d.get("preorder_dates_given"))),
        industry_id=cat["id"], industry=cat["name"], mcc=cat["mcc"] or None, naics=cat["naics"] or None,
        physical_goods=bool(cat["physical"]), high_risk_category=bool(cat["high_risk"]),
        industry_confidence=ind_conf,
        product_matches_industry=_bool(d.get("product_match")), product_match_confidence=_num(d.get("product_conf")),
        refund_ambiguous=FieldJudgement(value=_bool(d.get("refund_ambiguous")), confidence=_num(d.get("refund_conf")),
                                        evidence=_text(d.get("refund_evidence"))),
        delivery_risk=FieldJudgement(value=_bool(d.get("delivery_risk")), confidence=_num(d.get("delivery_conf")),
                                     evidence=_text(d.get("delivery_evidence"))),
        restricted_goods=FieldJudgement(value=_bool(d.get("restricted_goods")), confidence=_num(d.get("restricted_conf")),
                                        evidence=_text(d.get("restricted_evidence"))),
        asked=asked, notes=notes,
    )


MAX_ATTEMPTS = 3            # one call plus up to two retries
MAX_RETRY_WAIT = 60.0       # seconds; a rate limit asking for longer fails this site instead of stalling the batch
MAX_RATE_LIMIT_RETRIES = 4  # extra tries after HTTP 429; they do not use up MAX_ATTEMPTS


async def analyze_site(client: httpx.AsyncClient, site: SiteData, rules: Optional[RuleResult] = None,
                       declared_mcc: Optional[str] = None) -> LLMResult:
    """One structured LLM call, retried when the answer is not valid JSON or the server failed the request.

    Never raises for model or server problems: the site gets valid=False, so it goes to human review
    and the other sites in the batch still finish.
    """
    cfg = get_config()["llm"]
    text = text_for_llm(site, cfg["max_chars_per_site"])
    if not text.strip():
        return LLMResult(valid=False, error="no text to analyse")
    asked = fields_to_ask(rules)
    declared = industry_for_mcc(declared_mcc) if declared_mcc else ""
    hits = rules.restricted_hits if rules is not None else []
    hits_text = hits_for_prompt(hits)
    messages = build_messages(text, asked, declared or None, hits_text)
    use_cache = cache.enabled()
    cache_key = cache.key(messages) if use_cache else ""
    cached = cache.get(cache_key) if use_cache else None
    max_tokens = int(cfg.get("max_output_tokens", 120))
    last_error = ""
    attempts = rate_limited = 0
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        try:
            raw = cached if cached is not None else await chat_json(client, messages, max_tokens)
            cached = None                        # a cached answer that fails to parse is not used again
            result = parse_llm_json(raw, asked)
            if use_cache:
                cache.put(cache_key, raw)
            result = result.model_copy(update={"declared_mcc": declared_mcc or None, "declared_industry": declared})
            # The model saw the website text AND the keyword snippets, so quotes may come from either.
            result = apply_checks(result, text + ("\n" + hits_text if hits_text else ""), hits)
            return score_confidence(result, site)
        except (ValueError, ValidationError) as e:
            last_error = f"invalid LLM output: {type(e).__name__}"
        except httpx.HTTPError as e:
            last_error = f"LLM request failed: {type(e).__name__}"
        except LLMError as e:
            last_error = f"LLM request failed: {e}"
            if e.daily_limit:
                break                            # daily quota used up: retrying within minutes cannot help
            if e.output_cut_off:
                max_tokens *= 2                  # reasoning used up the output budget: double it (400 -> 800 -> 1600)
            elif e.status == 429:
                wait = e.retry_after if e.retry_after is not None else 5.0
                rate_limited += 1
                if wait > MAX_RETRY_WAIT or rate_limited > MAX_RATE_LIMIT_RETRIES:
                    break
                await asyncio.sleep(wait)
                attempts -= 1                    # waiting out a rate limit is not a failed attempt
            elif e.status is not None and 400 <= e.status < 500:
                break                            # e.g. wrong API key or model name: retrying will not help
    return LLMResult(valid=False, error=last_error)
