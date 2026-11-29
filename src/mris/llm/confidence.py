"""Confidence scoring for LLM-generated fields. Owner: Member 4.

A field's confidence starts from the model's own number, which is almost always 0.9-1.0 and so cannot tell good
answers from bad ones by itself. It is then lowered by signals the code can check:

  signal                                            effect                      where
  evidence quote not on the page                    capped (unverified cap)     llm/judgements.py
  model verdict disagrees with its extracted facts  capped                      llm/judgements.py
  rules disagree (return window, keyword matches)   capped                      llm/judgements.py
  model left out the confidence key                 0                           llm/analyze.py
  no evidence quote / product words given           x no_evidence_factor        here
  judged without the dedicated page (no refund or   x no_dedicated_page_factor  here
    shipping page was crawled)

Finally an optional calibration map (config/calibration.yaml, fitted on labelled data by
`python -m mris.eval.run_eval labels.csv --write-calibration config/calibration.yaml`) turns the score into the
observed accuracy for that score range. Without it the scores rank answers by trust but are not probabilities.
Every adjustment is added to llm.notes, which the output shows in llm_validation_notes.
"""
import os
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

import yaml

from ..config import ROOT, get_config
from ..schema import LLMResult, SiteData

FIELDS = ("industry", "product_match", "refund", "delivery", "restricted")


@lru_cache(maxsize=4)
def _load_calibration(path: str, mtime: float) -> Dict[str, List[Tuple[float, float]]]:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    out = {}
    for field, points in (data.get("fields") or {}).items():
        pts = sorted((float(a), float(b)) for a, b in points)
        if pts:
            out[field] = pts
    return out


def calibration() -> Dict[str, List[Tuple[float, float]]]:
    """{field: [(raw score, calibrated score), ...]} from the calibration file, or {} if there is none."""
    rel = get_config().get("confidence", {}).get("calibration_file", "config/calibration.yaml")
    path = rel if os.path.isabs(rel) else str(ROOT / rel)
    if not os.path.exists(path):
        return {}
    return _load_calibration(path, os.path.getmtime(path))


def calibrate(field: str, score: float, table: Optional[Dict] = None) -> float:
    """Piecewise-linear map through the field's points; unchanged if the field has no points."""
    pts = (table if table is not None else calibration()).get(field)
    if not pts:
        return score
    if score <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if score <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (score - x0) / (x1 - x0)
    return pts[-1][1]


def score_confidence(llm: LLMResult, site: SiteData) -> LLMResult:
    """Apply the evidence / coverage factors and the calibration map to every field that was asked."""
    if not llm.valid:
        return llm
    cfg = get_config().get("confidence", {})
    f_evidence = float(cfg.get("no_evidence_factor", 0.85))
    f_page = float(cfg.get("no_dedicated_page_factor", 0.85))
    crawled = {p.page_type for p in site.pages if p.text}
    notes = list(llm.notes)
    table = calibration()
    update = {}

    def factor(conf: float, applies: bool, f: float, note: str) -> float:
        if applies and f < 1.0:
            notes.append(f"{note} (x{f:g})")
            return conf * f
        return conf

    if "industry" in llm.asked:
        c = factor(llm.industry_confidence, not llm.industry_evidence, f_evidence,
                   "industry: no product words given as evidence")
        update["industry_confidence"] = round(calibrate("industry", c, table), 3)
    if "product_match" in llm.asked:
        update["product_match_confidence"] = round(calibrate("product_match", llm.product_match_confidence, table), 3)

    for field, attr, pages in (("refund", "refund_ambiguous", {"refund"}),
                               ("delivery", "delivery_risk", {"shipping", "refund"}),
                               ("restricted", "restricted_goods", None)):
        if field not in llm.asked:
            continue
        j = getattr(llm, attr)
        c = j.confidence
        # A "no restricted goods" answer has nothing to quote; every other answer should point at the text.
        needs_quote = field != "restricted" or j.value is True
        c = factor(c, needs_quote and not j.evidence, f_evidence, f"{field}: no evidence quote given")
        if pages is not None:
            c = factor(c, not (crawled & pages), f_page,
                       f"{field}: judged without a dedicated {' or '.join(sorted(pages))} page")
        update[attr] = j.model_copy(update={"confidence": round(calibrate(field, c, table), 3)})

    update["notes"] = notes
    return llm.model_copy(update=update)
