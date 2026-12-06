"""scripts/eval_report.py: report figures from saved predictions (no crawling, no LLM)."""
import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_report", ROOT / "scripts" / "eval_report.py")
eval_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_report)

LABELS = pd.DataFrame([
    {"url": "a.com", "decision": "Human_review", "industry_id": "2", "mcc": "5651", "naics": "", "product_match": "TRUE",
     "delayed_delivery": "yes", "restricted_goods": "no", "missing_terms_of_service": "no",
     "ambiguous_refund_policy": "no", "missing_contact_info": "no", "notes": "slow delivery"},
    {"url": "b.com", "decision": "No_review", "industry_id": "2", "mcc": "5651", "naics": "", "product_match": "TRUE",
     "delayed_delivery": "no", "restricted_goods": "no", "missing_terms_of_service": "no",
     "ambiguous_refund_policy": "no", "missing_contact_info": "no", "notes": ""},
    {"url": "c.com", "decision": "Human_review", "industry_id": "2", "mcc": "5651", "naics": "", "product_match": "TRUE",
     "delayed_delivery": "no", "restricted_goods": "no", "missing_terms_of_service": "yes",
     "ambiguous_refund_policy": "no", "missing_contact_info": "no", "notes": ""},
])


def pred(url, decision, status="ok", reasons="", mcc="5651", **flags):
    row = {"url": url, "routing_decision": decision, "fetch_status": status, "review_reasons": reasons, "mcc": mcc,
           "naics": "", "product_match": "True", "industry_confidence": "0.9", "product_match_confidence": "0.9",
           "refund_confidence": "", "delivery_confidence": "0.9", "restricted_confidence": "0.9"}
    for f in eval_report.FLAGS:
        row[f"flag_{f}"] = str(flags.get(f, False))
    return row


def test_report_figures(tmp_path):
    preds = pd.DataFrame([
        pred("a.com", "NO_HUMAN_REVIEW"),                                              # missed risky site
        pred("b.com", "HUMAN_REVIEW", reasons="No contact information found | Low LLM confidence: refund policy",
             mcc="5699", missing_contact_info=True),                                   # extra review, wrong MCC
        pred("c.com", "HUMAN_REVIEW", status="blocked"),                               # not fetched
    ])
    lp, pp = tmp_path / "labels.csv", tmp_path / "preds.csv"
    LABELS.to_csv(lp, index=False)
    preds.to_csv(pp, index=False)
    out = eval_report.main(str(lp), str(pp))
    assert out["all_sites"]["n_sites"] == 3 and out["fetched_sites"]["n_sites"] == 2
    assert out["fetch_failures"] == [{"url": "c.com", "fetch_status": "blocked"}]
    assert [m["url"] for m in out["missed_risky_sites"]] == ["a.com"]
    assert out["extra_reviews"]["sites"] == 1
    assert out["extra_reviews"]["causes"] == {"missing contact information": 1, "low LLM confidence": 1}
    assert out["extra_reviews"]["low_confidence_only"] == 0
    assert out["mcc_mixups"] == [{"label": "5651", "mris": "5699", "sites": 1}]
    cat = out["per_category"][0]
    assert (cat["sites"], cat["mcc_correct"], cat["label_review"], cat["mris_review"], cat["missed"]) == (2, 1, 1, 1, 1)
    assert (cat["extra_reviews"], cat["flag_tp"], cat["flag_fp"], cat["flag_fn"]) == (1, 0, 1, 1)


def test_automation_rate_is_the_share_of_low_risk_sites_approved():
    from mris.eval.metrics import evaluate
    labels = pd.DataFrame({"url": ["a", "b", "c", "d", "e"],
                           "decision": ["No_review", "No_review", "No_review", "No_review", "Human_review"]})
    preds = pd.DataFrame({"url": ["a", "b", "c", "d", "e"],
                          "routing_decision": ["NO_HUMAN_REVIEW", "HUMAN_REVIEW", "HUMAN_REVIEW", "HUMAN_REVIEW",
                                               "NO_HUMAN_REVIEW"]})
    m = evaluate(labels, preds)
    assert m["automation_rate"] == 0.25            # 1 of the 4 low-risk sites approved
    assert m["false_negative_rate"] == 1.0         # the risky site was approved: not counted as automation
