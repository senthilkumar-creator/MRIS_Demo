"""Evaluation figures for the report, from SAVED predictions (no crawling, no LLM calls).

Compares a predictions CSV (written by results_to_dataframe, e.g. from run_eval or the CLI) with hand labels and
prints JSON: overall metrics on all sites and on the sites that could be fetched, confidence reliability, results per
labelled industry (with false positives and negatives), fetch failures, missed risky sites, the most common MCC mix-ups, and the causes of reviews that
the labels do not ask for.

Usage (from the project root):
    python scripts/eval_report.py data/List_100SItes_ManualData.csv data/eval_101_predictions.csv
"""
import argparse
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from mris.eval.metrics import FLAGS, _code, _truthy, evaluate, reliability  # noqa: E402
from mris.industries import get_category  # noqa: E402

# Phrases of review_reasons, in the order they are reported.
CAUSES = [("missing Terms of Service", "No Terms of Service found"),
          ("missing contact information", "No contact information found"),
          ("no refund policy found", "No refund or return policy found"),
          ("ambiguous refund policy (LLM)", "Ambiguous refund policy detected"),
          ("delivery risk (LLM)", "Delivery timeline risk detected"),
          ("no delivery information found", "No delivery information found"),
          ("restricted goods", "Possible restricted goods"),
          ("high-risk industry", "Industry category is restricted or high risk"),
          ("product / industry mismatch or unclear", "Product catalog does not"),
          ("product / industry mismatch or unclear", "Could not determine product"),
          ("inconclusive LLM answer", "Inconclusive LLM judgment"),
          ("low LLM confidence", "Low LLM confidence"),
          ("invalid LLM output", "LLM answer unusable"),
          ("young domain", "Young domain")]


def is_review(v) -> bool:
    return str(v).strip().upper() == "HUMAN_REVIEW"


def causes(reasons: str) -> set:
    return {name for name, phrase in CAUSES if phrase in reasons}


def main(labels_path: str, preds_path: str) -> dict:
    labels = pd.read_csv(labels_path, dtype=str).fillna("")
    raw = pd.read_csv(preds_path, dtype=str)            # empty confidences stay NaN for reliability()
    preds = raw.fillna("")
    ok = preds[preds["fetch_status"] == "ok"]
    out = {"all_sites": evaluate(labels, preds), "fetched_sites": evaluate(labels, ok)}
    out["fetched_sites"]["confidence_reliability"] = reliability(labels, raw[raw["fetch_status"] == "ok"])
    out["fetch_status"] = preds["fetch_status"].value_counts().to_dict()
    out["fetch_failures"] = preds.loc[preds["fetch_status"] != "ok", ["url", "fetch_status"]].to_dict("records")

    m = labels.merge(ok, on="url", suffixes=("_label", "_pred"))
    m["label_review"] = m["decision"].map(is_review)
    m["pred_review"] = m["routing_decision"].map(is_review)
    m["label_share"] = m["label_review"].mean()

    # Results per labelled industry (category name from the label's industry_id).
    def name(i):
        cat = get_category(i)
        return cat["name"] if cat else "(no industry_id)"
    m["category"] = m["industry_id"].map(name)
    # False positives / negatives per category: routing (extra reviews, missed risky sites) and the five flags summed.
    rows = []
    for cat, g in m.groupby("category"):
        lab = pd.DataFrame({f: g[f].map(_truthy) for f in FLAGS})
        prd = pd.DataFrame({f: g[f"flag_{f}"].map(_truthy) for f in FLAGS})
        rows.append({"category": cat, "sites": len(g),
                     "mcc_correct": int((g["mcc_label"].map(_code) == g["mcc_pred"].map(_code)).sum()),
                     "label_review": int(g["label_review"].sum()), "mris_review": int(g["pred_review"].sum()),
                     "missed": int((g["label_review"] & ~g["pred_review"]).sum()),
                     "extra_reviews": int((~g["label_review"] & g["pred_review"]).sum()),
                     "flag_tp": int((lab & prd).sum().sum()), "flag_fp": int((~lab & prd).sum().sum()),
                     "flag_fn": int((lab & ~prd).sum().sum())})
    out["per_category"] = sorted(rows, key=lambda r: (-r["sites"], r["category"]))

    # The worst error: a site the reviewer sends to review that MRIS approves.
    missed = m[m["label_review"] & ~m["pred_review"]]
    out["missed_risky_sites"] = [{"url": r["url"], "label_flags": [f for f in FLAGS if _truthy(r[f])],
                                  "notes": r["notes"]} for _, r in missed.iterrows()]

    wrong = m[m["mcc_label"].map(_code) != m["mcc_pred"].map(_code)]
    pairs = collections.Counter(zip(wrong["mcc_label"].map(_code), wrong["mcc_pred"].map(_code)))
    out["mcc_mixups"] = [{"label": a, "mris": b, "sites": n} for (a, b), n in pairs.most_common(8)]

    extra = m[~m["label_review"] & m["pred_review"]]
    cnt, sole = collections.Counter(), collections.Counter()
    for reasons in extra["review_reasons"]:
        c = causes(reasons)
        cnt.update(c)
        if c <= {"low LLM confidence"}:
            sole["only low LLM confidence"] += 1
    out["extra_reviews"] = {"sites": len(extra), "causes": dict(cnt.most_common()),
                            "low_confidence_only": sole["only low LLM confidence"]}
    out["review_causes_all_fetched"] = dict(collections.Counter(
        c for reasons in m.loc[m["pred_review"], "review_reasons"] for c in causes(reasons)).most_common())
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("labels")
    ap.add_argument("predictions")
    a = ap.parse_args()
    print(json.dumps(main(a.labels, a.predictions), indent=2, ensure_ascii=False))
