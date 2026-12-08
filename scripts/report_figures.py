"""Draw the figures of docs/final_report.md into docs/figures/ (PNG, for the published article).

The numbers are the published results (docs/evaluation_report.md sections 4, 13-16, docs/performance_testing.md
section 14, docs/llm_validation_plan.md section 6); routing counts are recomputed from the saved predictions.

Usage (project folder; needs matplotlib, which the application itself does not use):
    pip install matplotlib
    python scripts/report_figures.py
"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "figures"
sys.path.insert(0, str(ROOT / "scripts"))

# Reference palette (dataviz skill, light mode): categorical slots in fixed order, text inks, recessive grid.
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 11, "text.color": TEXT, "axes.labelcolor": TEXT2,
    "axes.edgecolor": GRID, "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.spines.top": False,
    "axes.spines.right": False, "axes.spines.left": False, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
    "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.pad_inches": 0.25,
})


def _title(ax, title, subtitle):
    ax.set_title(title, loc="left", fontsize=14, fontweight="bold", color=TEXT, pad=26)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=10.5, color=TEXT2, va="bottom")


def _bars(ax, x, heights, width, color, labels):
    bars = ax.bar(x, heights, width, color=color, edgecolor=SURFACE, linewidth=2, zorder=3)
    for b, lab in zip(bars, labels):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, lab, ha="center", va="bottom", fontsize=9.5,
                color=TEXT, zorder=4, bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1))
    return bars


def pipeline():
    steps = [("Merchant URLs", "CSV, API or dashboard"), ("Crawler", "home + policy pages,\nrobots.txt, limits"),
             ("Cleaning", "visible text,\nrelevant passages"),
             ("Rules", "checkout, gateways,\nTerms page, contact,\nrefund page present?"),
             ("LLM", "one call per site:\nindustry, refund wording,\ndelivery, restricted goods"),
             ("Checks", "evidence, facts,\nconfidence"), ("Decision engine", "HUMAN_REVIEW or\nNO_HUMAN_REVIEW")]
    fig, ax = plt.subplots(figsize=(16, 3.1))
    ax.set_xlim(0, len(steps) * 2.25)
    ax.set_ylim(0, 2.2)
    ax.axis("off")
    for i, (name, detail) in enumerate(steps):
        x = 0.1 + i * 2.25
        llm = name.startswith("LLM")
        ax.add_patch(FancyBboxPatch((x, 0.45), 1.95, 1.25, boxstyle="round,pad=0.02,rounding_size=0.08",
                                    facecolor="#e6f0fc" if not llm else "#fde7dc",
                                    edgecolor=BLUE if not llm else ORANGE, linewidth=1.5))
        ax.text(x + 0.975, 1.42, name, ha="center", va="center", fontsize=10, fontweight="bold")
        ax.text(x + 0.975, 0.9, detail, ha="center", va="center", fontsize=8.4, color=TEXT2, linespacing=1.35)
        if i < len(steps) - 1:
            ax.annotate("", xy=(x + 2.23, 1.07), xytext=(x + 1.97, 1.07),
                        arrowprops=dict(arrowstyle="-|>", color=TEXT2, lw=1.4))
    ax.text(0.1, 2.05, "MRIS pipeline: one site from URL to routing decision", fontsize=14, fontweight="bold")
    ax.text(0.1, 0.12, "Deterministic steps in blue. Orange: one LLM request per site that asks all four questions "
            "together (saves tokens and time). The code, not the model, makes the final decision.",
            fontsize=9.5, color=TEXT2)
    fig.savefig(OUT / "fig1_pipeline.png")
    plt.close(fig)


def evaluations():
    measures = ["False-negative rate\n(lower is better)", "Automation rate\n(higher is better)",
                "Routing agreement\nwith reviewers"]
    runs = [("Evaluation 1 (baseline)", [3.6, 17.5, 63], BLUE), ("Evaluation 2: detection fixes", [1.8, 25.7, 70], ORANGE),
            ("Evaluation 3: policy-page discovery", [1.8, 24.3, 69], AQUA)]
    fig, ax = plt.subplots(figsize=(10, 5))
    w = 0.26
    for k, (name, vals, color) in enumerate(runs):
        _bars(ax, [i + (k - 1) * w for i in range(3)], vals, w * 0.92, color, [f"{v:g}%" for v in vals])
        ax.bar([0], [0], color=color, label=name)
    ax.set_xticks(range(3), measures)
    ax.set_ylim(0, 80)
    ax.set_ylabel("% of fetched sites")
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="x", length=0)
    ax.legend(frameon=False, loc="upper left", fontsize=9.5)
    _title(ax, "Three evaluations on the same 101 labelled sites",
           "Missed risky sites halved while more low-risk sites were cleared without review")
    fig.savefig(OUT / "fig2_evaluations.png")
    plt.close(fig)


def flags():
    names = ["Missing Terms of Service", "Ambiguous refund policy", "Delayed delivery", "Missing contact information",
             "Restricted goods"]
    recall = [0.95, 0.80, 0.46, 0.67, 0.13]
    precision = [0.70, 0.67, 0.69, 0.31, 0.25]
    fig, ax = plt.subplots(figsize=(10, 5))
    y = list(range(len(names)))[::-1]
    h = 0.36
    for vals, color, label, off in ((recall, BLUE, "Recall: share of real problems flagged", h / 2),
                                    (precision, ORANGE, "Precision: share of flags that are right", -h / 2)):
        bars = ax.barh([v + off for v in y], vals, h * 0.9, color=color, edgecolor=SURFACE, linewidth=2,
                       label=label, zorder=3)
        for b, v in zip(bars, vals):
            ax.text(v + 0.01, b.get_y() + b.get_height() / 2, f"{v:.2f}", va="center", fontsize=9.5, color=TEXT)
    ax.set_yticks(y, names)
    ax.set_xlim(0, 1.08)
    ax.xaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="y", length=0)
    ax.legend(frameon=False, loc="lower right", fontsize=9.5)
    _title(ax, "Risk flags: recall and precision",
           "Third evaluation (93 fetched sites); contact measured on the saved crawl after the help-centre rule")
    fig.savefig(OUT / "fig3_risk_flags.png")
    plt.close(fig)


def routing():
    import eval_report
    r = eval_report.main(str(ROOT / "data" / "List_100SItes_ManualData.csv"),
                         str(ROOT / "data" / "eval_101_predictions_run3.csv"))
    cats = r["per_category"]
    label_review = sum(c["label_review"] for c in cats)
    missed = sum(c["missed"] for c in cats)
    extra = sum(c["extra_reviews"] for c in cats)
    n = sum(c["sites"] for c in cats)
    cells = [[label_review - missed, extra], [missed, n - label_review - extra]]
    texts = [["Risky, reviewed\n(correct)", "Low-risk, reviewed\n(extra work)"],
             ["Risky, not reviewed\n(missed)", "Low-risk, not reviewed\n(automated)"]]
    fills = [["#cce3fd", "#fde7dc"], ["#f9c9c9", "#cce3fd"]]
    fig, ax = plt.subplots(figsize=(7.5, 5.2))
    ax.set_xlim(0, 2)
    ax.set_ylim(0, 2)
    ax.axis("off")
    for i in range(2):
        for j in range(2):
            ax.add_patch(FancyBboxPatch((j + 0.04, 1 - i + 0.04), 0.92, 0.88, boxstyle="round,pad=0,rounding_size=0.04",
                                        facecolor=fills[i][j], edgecolor=SURFACE, linewidth=2))
            ax.text(j + 0.5, 1.58 - i, str(cells[i][j]), ha="center", va="center", fontsize=26, fontweight="bold")
            ax.text(j + 0.5, 1.3 - i, texts[i][j], ha="center", va="center", fontsize=9.5, color=TEXT2)
    ax.text(0.5, 2.03, "Reviewers: HUMAN_REVIEW", ha="center", fontsize=10, color=TEXT2)
    ax.text(1.5, 2.03, "Reviewers: NO_HUMAN_REVIEW", ha="center", fontsize=10, color=TEXT2)
    ax.text(-0.04, 1.5, "MRIS:\nHUMAN_\nREVIEW", ha="right", va="center", fontsize=10, color=TEXT2)
    ax.text(-0.04, 0.5, "MRIS:\nNO_HUMAN_\nREVIEW", ha="right", va="center", fontsize=10, color=TEXT2)
    ax.text(-0.3, 2.32, f"Routing on {n} fetched sites (third evaluation)", fontsize=14, fontweight="bold")
    ax.text(-0.3, 2.18, f"{missed} of {label_review} risky sites not sent to review; {n - label_review - extra} of "
            f"{n - label_review} low-risk sites automated", fontsize=10.5, color=TEXT2)
    fig.savefig(OUT / "fig4_routing.png")
    plt.close(fig)


def crawl_speed():
    levels = ["10 sites at once", "30 sites at once", "50 sites at once"]
    before = [(120, 292), (205, 212), (122, 160)]
    after = [(50, 50), (23, 24), (20, 22)]
    fig, ax = plt.subplots(figsize=(10, 4.8))
    w = 0.36
    for k, (rng, color, name) in enumerate(((before, ORANGE, "Before: parsing on one core"),
                                            (after, BLUE, "After: parsing in worker processes"))):
        vals = [hi for _, hi in rng]
        labels = [f"{lo}-{hi} s" if lo != hi else f"{hi} s" for lo, hi in rng]
        _bars(ax, [i + (k - 0.5) * w for i in range(3)], vals, w * 0.92, color, labels)
        ax.bar([0], [0], color=color, label=name)
    ax.axhline(60, color=TEXT2, linewidth=1, linestyle=(0, (4, 3)), zorder=2)
    ax.text(2.62, 63, "60 s target", ha="right", fontsize=9.5, color=TEXT2)
    ax.set_xticks(range(3), levels)
    ax.set_ylabel("Seconds for 101 sites (slowest run)")
    ax.set_ylim(0, 320)
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="x", length=0)
    ax.legend(frameon=False, loc="upper right", fontsize=9.5)
    _title(ax, "Crawl, cleaning and rules for 101 live sites (no LLM)",
           "Before the fix, runs at 30 and 50 also failed to crawl 19-45 of the sites (timeouts)")
    fig.savefig(OUT / "fig5_crawl_speed.png")
    plt.close(fig)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for draw in (pipeline, evaluations, flags, routing, crawl_speed):
        draw()
    print("written:", ", ".join(p.name for p in sorted(OUT.glob("*.png"))))
