"""Run MRIS on a labeled CSV and print the metrics.   Owner: Member 5.

Usage (from the project root):
    python -m mris.eval.run_eval data/labels_dev.csv [repeats]
repeats (default 1): run the whole set several times and report how often each answer stays the same.
An optional declared_mcc column is passed to the product / industry match.
Set MRIS_LLM_MODE=mock to test the script without a model.
"""
import asyncio
import json
import sys
import pandas as pd

from ..pipeline import assess_urls, results_to_dataframe
from .metrics import FLAGS, evaluate, stability


def main(path: str, repeats: int = 1) -> None:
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
    metrics["seconds_total"] = round(seconds, 3)
    metrics["seconds_per_site"] = round(seconds / max(len(labels) * len(runs), 1), 3)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1)
