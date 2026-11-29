"""Run MRIS on a labeled CSV and print the metrics.   Owner: Member 5.

Usage (from the project root):
    python -m mris.eval.run_eval data/labels_dev.csv [repeats] [--write-calibration config/calibration.yaml]
repeats (default 1): run the whole set several times and report how often each answer stays the same.
--write-calibration: fit confidence calibration points from the labels (see llm/confidence.py).
Use a different labelled set to check the calibrated scores than the one used to fit them.
An optional declared_mcc column is passed to the product / industry match.
Set MRIS_LLM_MODE=mock to test the script without a model.
"""
import argparse
import asyncio
import json

import pandas as pd
import yaml

from ..pipeline import assess_urls, results_to_dataframe
from .metrics import FLAGS, evaluate, fit_calibration, reliability, stability


def main(path: str, repeats: int = 1, write_calibration: str | None = None) -> None:
    labels = pd.read_csv(path, dtype=str)
    declared = {}
    if "declared_mcc" in labels:
        declared = {u: m for u, m in zip(labels["url"], labels["declared_mcc"]) if isinstance(m, str) and m.strip()}
    runs, seconds = [], 0.0
    for _ in range(max(1, repeats)):
        resp = asyncio.run(assess_urls(labels["url"].tolist(), declared))
        runs.append(results_to_dataframe(resp.results))
        seconds += resp.elapsed_seconds
    metrics = evaluate(labels, runs[0])
    metrics["stability"] = stability(runs, ["routing_decision", "mcc", "product_match"] + [f"flag_{f}" for f in FLAGS])
    metrics["confidence_reliability"] = rel = reliability(labels, runs[0])
    if write_calibration:
        fields = fit_calibration(rel)
        with open(write_calibration, "w", encoding="utf-8") as f:
            f.write(f"# Fitted by run_eval on {path} ({len(labels)} sites). Points: [raw score, observed accuracy].\n")
            yaml.safe_dump({"fields": fields}, f, sort_keys=False)
        metrics["calibration_written"] = {"path": write_calibration, "fields": sorted(fields)}
    metrics["seconds_total"] = round(seconds, 3)
    metrics["seconds_per_site"] = round(seconds / max(len(labels) * len(runs), 1), 3)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Evaluate MRIS on a labelled CSV")
    ap.add_argument("labels")
    ap.add_argument("repeats", nargs="?", type=int, default=1)
    ap.add_argument("--write-calibration", metavar="PATH")
    a = ap.parse_args()
    main(a.labels, a.repeats, a.write_calibration)
