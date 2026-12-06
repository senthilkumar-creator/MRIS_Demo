"""Turns the facts the model extracted into decisions, using thresholds from config. Owner: Member 4.

The model answers each risk question twice: a verdict (refund_ambiguous, delivery_risk) and the facts behind it
(return window, delivery days, ...). Here the code
  1. checks that quoted evidence really appears in the text the model was given,
  2. decides the risk from the facts with fixed, configurable rules,
  3. compares that with the model's own verdict.
When the facts settle the question, the code's decision wins. When the evidence is not on the page or the two
disagree, confidence is capped so the decision engine sends the site to human review. Every adjustment is
written to llm.notes so reviewers can see why.
"""
import re
from typing import List, Optional, Tuple

from ..config import get_config
from ..rules.restricted import restricted_categories
from ..schema import DeliveryFacts, FieldJudgement, LLMResult, RefundFacts, RestrictedHit

# A return window stated in the page, used to cross-check the model ("returns accepted within 30 days",
# "30-day return policy"). Only in a return / refund context, so "ships within 2 days" does not count.
RETURN_WINDOW_RE = re.compile(
    r"(?:return|refund|exchange)[^.]{0,80}?\bwithin\s+(\d{1,3})\s+(?:calendar\s+|business\s+)?days?"
    r"|\b(\d{1,3})[- ]day\s+(?:return|refund|money[- ]back|exchange)", re.I)


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'").replace("–", "-").replace("—", "-")
    return " ".join(s.split())


def quote_found(quote: str, text: str) -> bool:
    """True if the quote appears in the text, allowing small differences (punctuation, a changed word)."""
    q, t = _norm(quote).strip(" .,;:'\""), _norm(text)
    if len(q) < 4:
        return False
    if q in t:
        return True
    words = [w for w in re.findall(r"[a-z0-9]+", q) if len(w) > 2]
    return bool(words) and sum(1 for w in words if w in t) / len(words) >= 0.8


def words_found(evidence: str, text: str) -> bool:
    """Industry evidence is a comma-separated list of product words: at least half must be on the page."""
    items = [i.strip() for i in (evidence or "").split(",") if i.strip()]
    return bool(items) and sum(1 for i in items if quote_found(i, text)) * 2 >= len(items)


def refund_from_facts(f: RefundFacts) -> Tuple[Optional[bool], str]:
    """(ambiguous?, reason). None = the facts do not settle the question."""
    if f.discretionary:
        return True, "refunds are at the merchant's discretion"
    if f.contradiction:
        return True, "refund statements contradict each other"
    if f.final_sale:
        return False, "clear final-sale policy"
    if f.window_days is None and f.process_stated is False:
        return True, "no return window or return process stated"
    if f.window_days is None and f.process_stated is True:
        return True, "no return window stated"
    if f.window_days is not None and f.process_stated is False:
        return True, "no return process stated"
    if f.window_days is not None and f.process_stated is True:
        return False, f"{f.window_days}-day return window and a return process are stated"
    return None, ""


def delivery_from_facts(f: DeliveryFacts, max_days: int) -> Tuple[Optional[bool], str]:
    """(risk?, reason). None = the facts do not settle the question."""
    if f.preorder and f.preorder_dates_given is False:
        return True, "pre-order items without expected ship dates"
    if f.days_max is not None:
        if f.days_max > max_days:
            return True, f"delivery takes up to {f.days_max} days (limit {max_days})"
        return False, f"delivery within {f.days_max} days"
    return None, ""


def _combine(j: FieldJudgement, fact_value: Optional[bool], fact_reason: str, cap: float,
             label: str, notes: list) -> FieldJudgement:
    """Merge the model's verdict with the decision from facts."""
    if fact_value is None:
        return j
    conf = j.confidence
    if j.value is None:
        conf = min(conf, cap)
        notes.append(f"{label}: model gave no verdict; decided from extracted facts ({fact_reason})")
    elif j.value != fact_value:
        conf = min(conf, cap)
        notes.append(f"{label}: model verdict and extracted facts disagree ({fact_reason})")
    return FieldJudgement(value=fact_value, confidence=conf, evidence=j.evidence, reason=fact_reason)


def _check_evidence(j: FieldJudgement, text: str, cap: float, label: str, notes: list) -> FieldJudgement:
    if j.evidence and not quote_found(j.evidence, text):
        notes.append(f"{label}: quoted evidence not found on the page")
        return j.model_copy(update={"confidence": min(j.confidence, cap), "evidence": ""})
    return j


def restricted_reason(category_ids: List[str]) -> str:
    """'prohibited: Counterfeit and replica goods' / 'restricted: Tobacco and vaping, Alcohol'."""
    cats = restricted_categories()
    known = [c for c in category_ids if c in cats]
    if not known:
        return ""
    policy = "prohibited" if any(cats[c]["policy"] == "prohibited" for c in known) else "restricted"
    return policy + ": " + ", ".join(cats[c]["name"] for c in known)


def apply_checks(llm: LLMResult, text: str, hits: Optional[List[RestrictedHit]] = None) -> LLMResult:
    """Evidence checks, fact-based decisions and consistency checks for the fields that were asked.
    hits: restricted-goods keyword matches from the rules (the rule half of the hybrid check)."""
    if not llm.valid:
        return llm
    cfg = get_config()["decision"]
    if not cfg.get("evidence_check", True):
        return llm
    cap = float(cfg.get("unverified_confidence_cap", 0.5))
    max_days = int(cfg.get("max_delivery_days", 14))
    notes = list(llm.notes)
    update = {}

    if "industry" in llm.asked and llm.industry_evidence and not words_found(llm.industry_evidence, text):
        notes.append("industry: product words given as evidence not found on the page")
        update["industry_confidence"] = min(llm.industry_confidence, cap)

    if "refund" in llm.asked:
        j = _check_evidence(llm.refund_ambiguous, text, cap, "refund", notes)
        value, reason = refund_from_facts(llm.refund_facts)
        j = _combine(j, value, reason, cap, "refund", notes)
        stated = RETURN_WINDOW_RE.search(text)
        if stated and llm.refund_facts.window_days is None and j.value is True:
            days = stated.group(1) or stated.group(2)
            notes.append(f"refund: the page states a {days}-day return window that the model did not report")
            j = j.model_copy(update={"confidence": min(j.confidence, cap)})
        update["refund_ambiguous"] = j

    if "delivery" in llm.asked:
        j = _check_evidence(llm.delivery_risk, text, cap, "delivery", notes)
        value, reason = delivery_from_facts(llm.delivery_facts, max_days)
        j = _combine(j, value, reason, cap, "delivery", notes)
        if value is None and j.value is True and cfg.get("delivery_risk_needs_facts", True):
            # A risk verdict without a long delivery time or undated pre-orders was wrong 15 times out of 18 in the
            # 101-site evaluation (evidence such as delivery weekdays or free-shipping offers). Without facts the
            # code cannot decide: inconclusive, so a person checks it, but no delivery flag is raised.
            notes.append("delivery: model reported a delivery risk without a delivery time over the limit or "
                         "undated pre-orders; treated as unknown")
            j = j.model_copy(update={"value": None, "confidence": min(j.confidence, cap), "reason": ""})
        update["delivery_risk"] = j

    if "restricted" in llm.asked:
        j = _check_evidence(llm.restricted_goods, text, cap, "restricted", notes)
        if j.value is True:
            reason = restricted_reason(llm.restricted_categories)
            if not reason and hits:          # model confirmed a sale without naming it: use the keyword matches
                reason = restricted_reason([h.category for h in hits])
                reason = reason + " (category from keyword matches)" if reason else ""
            j = j.model_copy(update={"reason": reason})
        elif llm.restricted_categories:
            notes.append("restricted: model listed restricted categories but answered that none are sold")
            j = j.model_copy(update={"confidence": min(j.confidence, cap)})
        min_hits = int(cfg.get("restricted_min_hits", 3))
        strong = [h for h in (hits or []) if h.count >= min_hits]
        if j.value is not True and strong:
            names = ", ".join(f"{h.category} ({h.count})" for h in strong)
            notes.append(f"restricted: keyword matches not confirmed by the model: {names}")
            j = j.model_copy(update={"confidence": min(j.confidence, cap)})
        update["restricted_goods"] = j

    update["notes"] = notes
    return llm.model_copy(update=update)
