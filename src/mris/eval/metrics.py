"""Evaluation metrics. Owner: Member 5.

Compares MRIS output with hand labels (data/labels_*.csv, see labels_template.csv).
Priority metric: false-negative rate = risky sites that MRIS would send to NO_HUMAN_REVIEW.
"""
from typing import Dict, List
import pandas as pd

FLAGS = ["delayed_delivery", "restricted_goods", "missing_terms_of_service", "ambiguous_refund_policy", "missing_contact_info"]


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y")


def prf(tp: int, fp: int, fn: int) -> Dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3), "tp": tp, "fp": fp, "fn": fn}


def evaluate(labels: pd.DataFrame, preds: pd.DataFrame) -> Dict:
    """labels columns: url, decision (HUMAN_REVIEW / NO_HUMAN_REVIEW), + one column per flag.
    preds: output of results_to_dataframe()."""
    df = labels.rename(columns={"decision": "decision_true"}).merge(
        preds.rename(columns={"routing_decision": "decision_pred"}), on="url")
    out: Dict = {"n_sites": len(df)}
    if df.empty:
        return out
    true_review = df["decision_true"].str.upper().eq("HUMAN_REVIEW")
    pred_review = df["decision_pred"].str.upper().eq("HUMAN_REVIEW")
    out["routing_agreement"] = round(float((true_review == pred_review).mean()), 3)
    out["false_negative_rate"] = round(float((true_review & ~pred_review).sum() / max(true_review.sum(), 1)), 3)
    # Share of the low-risk sites (labelled NO_HUMAN_REVIEW) that MRIS also approves: work taken off the reviewers.
    out["automation_rate"] = round(float((~true_review & ~pred_review).sum() / max((~true_review).sum(), 1)), 3)
    out["human_review_share_pred"] = round(float(pred_review.mean()), 3)
    per_flag = {}
    for f in FLAGS:
        t = df[f].map(_truthy) if f in df else None
        pcol = f"flag_{f}"
        if t is None or pcol not in df:
            continue
        pr = df[pcol].map(_truthy)
        per_flag[f] = prf(int((t & pr).sum()), int((~t & pr).sum()), int((t & ~pr).sum()))
    out["per_flag"] = per_flag
    # Industry classification: share of labelled sites whose code matches the label exactly.
    for code in ("mcc", "naics"):
        tcol, pcol = f"{code}_x", f"{code}_y"            # label vs prediction after the merge
        if tcol in df and pcol in df:
            known = df[tcol].map(_code) != ""
            if known.any():
                hits = df.loc[known, tcol].map(_code) == df.loc[known, pcol].map(_code)
                out[f"{code}_accuracy"] = round(float(hits.mean()), 3)
                out[f"{code}_labelled"] = int(known.sum())
    # Product / industry match: a mismatch is the positive (risky) class.
    if "product_match_x" in df and "product_match_y" in df:
        lab = df["product_match_x"].map(_tribool)
        pred = df["product_match_y"].map(_tribool)
        m = lab.notna()
        t, p = lab[m].eq(False), pred[m].ne(True)         # unknown prediction counts as "send to review"
        out["product_mismatch"] = prf(int((t & p).sum()), int((~t & p).sum()), int((t & ~p).sum()))
    return out


def _code(v) -> str:
    s = str(v).strip()
    if s.lower() in ("", "nan", "none"):
        return ""
    return s[:-2] if s.endswith(".0") else s


def _tribool(v):
    s = str(v).strip().lower()
    return True if s in ("1", "true", "yes", "y") else False if s in ("0", "false", "no", "n") else None


# field -> (label column, prediction column, confidence column); for flags the prediction is flag_<label>
RELIABILITY_FIELDS = {
    "industry": ("mcc", "mcc", "industry_confidence"),
    "product_match": ("product_match", "product_match", "product_match_confidence"),
    "refund": ("ambiguous_refund_policy", "flag_ambiguous_refund_policy", "refund_confidence"),
    "delivery": ("delayed_delivery", "flag_delayed_delivery", "delivery_confidence"),
    "restricted": ("restricted_goods", "flag_restricted_goods", "restricted_confidence"),
}
BINS = (0.0, 0.5, 0.7, 0.8, 0.9, 1.0001)


def reliability(labels: pd.DataFrame, preds: pd.DataFrame) -> Dict[str, dict]:
    """Does confidence match accuracy? Per field: Brier score and accuracy per confidence band.
    Only sites with a label and a confidence count (a rule-decided field has no confidence)."""
    lab = labels.set_index("url")
    pred = preds.set_index("url")
    out = {}
    for field, (lcol, pcol, ccol) in RELIABILITY_FIELDS.items():
        if lcol not in lab or pcol not in pred or ccol not in pred:
            continue
        rows = []
        for url in lab.index.intersection(pred.index):
            truth, conf = lab.at[url, lcol], pred.at[url, ccol]
            if field == "industry":
                truth = _code(truth)
                ok = truth != "" and truth == _code(pred.at[url, pcol])
            else:
                truth = _tribool(truth)
                guess = _tribool(pred.at[url, pcol])
                ok = truth is not None and guess == truth
            if (truth in ("", None)) or conf is None or pd.isna(conf):
                continue
            rows.append((float(conf), 1.0 if ok else 0.0))
        if not rows:
            continue
        bands = []
        for lo, hi in zip(BINS, BINS[1:]):
            inside = [(c, y) for c, y in rows if lo <= c < hi]
            if inside:
                bands.append({"range": f"{lo:.1f}-{min(hi, 1.0):.1f}", "n": len(inside),
                              "mean_confidence": round(sum(c for c, _ in inside) / len(inside), 3),
                              "accuracy": round(sum(y for _, y in inside) / len(inside), 3)})
        out[field] = {"n": len(rows), "brier": round(sum((c - y) ** 2 for c, y in rows) / len(rows), 4),
                      "bands": bands}
    return out


def fit_calibration(rel: Dict[str, dict], min_n: int = 10) -> Dict[str, list]:
    """Calibration points [mean confidence, observed accuracy] per field, from bands with at least min_n sites.
    Accuracy is made non-decreasing, so a higher raw score never maps to a lower calibrated one."""
    fields = {}
    for field, r in rel.items():
        pts = [[b["mean_confidence"], b["accuracy"]] for b in r["bands"] if b["n"] >= min_n]
        for i in range(1, len(pts)):
            pts[i][1] = max(pts[i][1], pts[i - 1][1])
        if len(pts) >= 2:
            fields[field] = pts
    return fields


def stability(runs: List[pd.DataFrame], columns: List[str]) -> Dict[str, float]:
    """Share of sites with the same value in every repeated run, per column (LLM answers can vary run to run)."""
    if len(runs) < 2:
        return {}
    out = {}
    for c in columns:
        if not all(c in r for r in runs):
            continue
        vals = [r.set_index("url")[c].astype(str) for r in runs]
        same = pd.concat(vals, axis=1).nunique(axis=1).eq(1)
        out[c] = round(float(same.mean()), 3)
    return out
