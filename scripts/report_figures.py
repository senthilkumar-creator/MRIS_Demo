"""Draw the figures of docs/final_report.md into docs/figures/ (PNG, for the published article).

The numbers are the published results (docs/evaluation_report.md sections 4, 13-18, docs/performance_testing.md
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
BLUE, ORANGE, AQUA, YELLOW, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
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


# Ten repeated runs on identical saved pages, paid tier, 11 December 2026 (evaluation_report.md section 17):
# five before and five after the retry fix; 98 sites, 54 labelled HUMAN_REVIEW and 44 NO_HUMAN_REVIEW.
REPEATED_MISSED = [1, 1, 2, 2, 2, 3, 2, 1, 2, 3]            # of 54 risky sites
REPEATED_CLEARED = [11, 13, 12, 11, 13, 12, 11, 12, 11, 13]  # of 44 low-risk sites
REPEATED_AGREEMENT = [65.3, 67.3, 65.3, 64.3, 66.3, 64.3, 64.3, 66.3, 64.3, 65.3]
REPEATED_REVIEW = [87.8, 85.7, 85.7, 86.7, 84.7, 84.7, 86.7, 86.7, 86.7, 83.7]  # % of the 98 sites sent to review

# The 10,000-site run, 11-12 December 2026 (evaluation_report.md section 18): unlabelled, so only the share of
# assessed sites sent to review can be shown. (label, % sent to review, assessed sites)
RUN_10K_REVIEW = [("All", 84.8, 9754), ("Shopify", 77.7, 3985), ("Others", 89.6, 5769)]


def _repeated():
    """(mean, lowest, highest) in % for the three measures of figure 2."""
    series = [[100 * m / 54 for m in REPEATED_MISSED], [100 * c / 44 for c in REPEATED_CLEARED], REPEATED_AGREEMENT]
    return [(sum(s) / len(s), min(s), max(s)) for s in series]


def _review_share(ax):
    """Right panel of figure 2: share sent to review, the one measure that needs no labels."""
    lo, hi = min(REPEATED_REVIEW), max(REPEATED_REVIEW)
    mean = sum(REPEATED_REVIEW) / len(REPEATED_REVIEW)
    ax.bar([0], [mean], 0.62, color=YELLOW, edgecolor=SURFACE, linewidth=2, zorder=3)
    ax.plot([0, 0], [lo, hi], color=TEXT, linewidth=1.5, zorder=5)
    for y in (lo, hi):
        ax.plot([-0.11, 0.11], [y, y], color=TEXT, linewidth=1.5, zorder=5)
    ax.text(0, hi + 1.5, f"{mean:.1f}%\n({lo:.0f}-{hi:.0f})", ha="center", va="bottom", fontsize=8.8, color=TEXT,
            zorder=6, linespacing=1.1, bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1))
    xs = [1.25 + i for i in range(len(RUN_10K_REVIEW))]
    _bars(ax, xs, [v for _, v, _ in RUN_10K_REVIEW], 0.62, MAGENTA, [f"{v:g}%" for _, v, _ in RUN_10K_REVIEW])
    ax.set_xticks([0] + xs, ["101\nlabelled\nsites,\nten runs"]
                  + [f"{name}\n{n:,}\nsites" for name, _, n in RUN_10K_REVIEW], fontsize=9)
    ax.text(sum(xs) / len(xs), -0.17, "10,000-site run (no labels)", transform=ax.get_xaxis_transform(),
            ha="center", va="top", fontsize=9.5, color=TEXT, fontweight="bold")
    ax.set_xlim(-0.6, xs[-1] + 0.6)
    ax.set_ylim(0, 100)
    ax.set_ylabel("% of assessed sites sent to review")
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="x", length=0)
    ax.set_title("Sent to review", loc="left", fontsize=14, fontweight="bold", color=TEXT, pad=26)
    ax.text(0, 1.02, "Same share at scale; Shopify shops less often", transform=ax.transAxes, fontsize=10.5,
            color=TEXT2, va="bottom")


def evaluations():
    measures = ["False-negative rate\n(lower is better)", "Automation rate\n(higher is better)",
                "Routing agreement\nwith reviewers"]
    runs = [("Evaluation 1 (baseline)", [3.6, 17.5, 63], BLUE), ("Evaluation 2: detection fixes", [1.8, 25.7, 70], ORANGE),
            ("Evaluation 3: policy-page discovery", [1.8, 24.3, 69], AQUA)]
    repeated = _repeated()
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.6), gridspec_kw={"width_ratios": [3.1, 1.35], "wspace": 0.22})
    w = 0.2
    offset = [-1.5, -0.5, 0.5, 1.5]
    for k, (name, vals, color) in enumerate(runs):
        _bars(ax, [i + offset[k] * w for i in range(3)], vals, w * 0.92, color, [f"{v:g}%" for v in vals])
        ax.bar([0], [0], color=color, label=name)
    # Fourth series: mean of the ten repeated runs, with a thin line from the lowest to the highest run.
    xs = [i + offset[3] * w for i in range(3)]
    means = [m for m, _, _ in repeated]
    ax.bar(xs, means, w * 0.92, color=YELLOW, edgecolor=SURFACE, linewidth=2, zorder=3,
           label="Ten repeated runs on saved pages (paid tier):\nmean, line from lowest to highest run")
    for x, (m, lo, hi) in zip(xs, repeated):
        ax.plot([x, x], [lo, hi], color=TEXT, linewidth=1.5, zorder=5, solid_capstyle="round")
        ax.plot([x - w * 0.18, x + w * 0.18], [lo, lo], color=TEXT, linewidth=1.5, zorder=5)
        ax.plot([x - w * 0.18, x + w * 0.18], [hi, hi], color=TEXT, linewidth=1.5, zorder=5)
        span = f"({lo:.1f}-{hi:.1f})" if hi < 10 else f"({lo:.0f}-{hi:.0f})"
        ax.text(x, hi + 1, f"{m:.1f}%\n{span}", ha="center", va="bottom", fontsize=8.8, color=TEXT,
                zorder=6, linespacing=1.1, bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1))
    ax.set_xticks(range(3), measures)
    ax.set_ylim(0, 82)
    ax.set_ylabel("% of fetched sites")
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="x", length=0)
    ax.legend(frameon=False, loc="upper left", fontsize=9.3)
    _title(ax, "Three evaluations and ten repeated runs on the 101 labelled sites",
           "Single runs vary by a few points, more than evaluations 2 and 3 differ from each other")
    _review_share(ax2)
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


GREY = "#8a94a6"  # neutral reference bar


def _crawl(ax):
    levels = ["10 sites at once", "30 sites at once", "50 sites at once"]
    before = [(120, 292), (205, 212), (122, 160)]
    after = [(50, 50), (23, 24), (20, 22)]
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


def _end_to_end(ax):
    """Full pipeline with the LLM, 101 labelled sites: free tier 6 Dec, paid tier 11 Dec 2026 (section 17).

    Its own colours (grey, aqua, magenta), so that it is not read with the before/after colours of the crawl chart."""
    top = 100
    cats = ["Crawl, cleaning and rules\n(no LLM)", "Full pipeline with the LLM\npaid tier",
            "Full pipeline with the LLM\nfree tier"]
    _bars(ax, [0], [23], 0.5, GREY, ["23 s"])
    _bars(ax, [1], [37.9], 0.5, AQUA, ["37.9 s"])
    # free tier: 927 s is far off the scale, so the bar is cut at the top with a break mark
    ax.bar([2], [top - 4], 0.5, color=MAGENTA, edgecolor=SURFACE, linewidth=2, zorder=3)
    for dy in (0, 3):
        ax.plot([1.76, 2.24], [top - 22 + dy - 1.5, top - 22 + dy + 1.5], color=SURFACE, linewidth=3, zorder=4,
                solid_capstyle="butt")
    ax.text(2, top - 10, "927 s\n(15.5 min)", ha="center", va="center", fontsize=10, color=TEXT, fontweight="bold",
            zorder=5)
    ax.axhline(60, color=TEXT2, linewidth=1, linestyle=(0, (4, 3)), zorder=2)
    ax.text(1.42, 62, "60 s target", ha="center", fontsize=9.5, color=TEXT2)
    ax.set_xticks(range(3), cats)
    ax.set_ylabel("Seconds for 101 sites")
    ax.set_ylim(0, top)
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.tick_params(axis="x", length=0)
    _title(ax, "End to end for 101 live sites, with the LLM",
           "Same code and model; the free tier allows only 8,000 tokens per minute (bar cut, not to scale)")


def crawl_speed():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(19, 5.2), gridspec_kw={"wspace": 0.18})
    _crawl(ax1)
    _end_to_end(ax2)
    fig.savefig(OUT / "fig5_crawl_speed.png")
    plt.close(fig)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for draw in (pipeline, evaluations, flags, routing, crawl_speed):
        draw()
    print("written:", ", ".join(p.name for p in sorted(OUT.glob("*.png"))))
