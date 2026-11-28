"""Recreate the published figure from the aggregate synthetic measurements."""
import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.ticker import FixedLocator

ROOT = Path(__file__).resolve().parents[1]
INK, MUTED, GRID = "#142F38", "#4D6268", "#D7E2DF"
TEAL, RUST, PALE = "#096B65", "#AA4A30", "#DCE9E5"


def measurements(data):
    arms = ("request_snapshot", "central_updates")
    correct = [sum(row[arm]["latest"] for row in data["pairs"]) for arm in arms]
    totals = [sum(row[arm]["tasks"] for row in data["pairs"]) for arm in arms]
    if len(set(totals)) != 1:
        raise ValueError("The paired arms must have the same denominator.")
    first, second = ("same_order", "different_order")
    conditions = {name: [r for r in data["cache"] if r["condition"] == name] for name in (first, second)}
    if any(len(rows) != 2 for rows in conditions.values()):
        raise ValueError("Both counterbalanced repetitions are required.")
    counts = []
    lengths = set()
    for rows in conditions.values():
        values = {r["cached"] for r in rows}
        if len(values) != 1:
            raise ValueError("Plot individual repetitions if their counts differ.")
        counts.append(values.pop())
        lengths.update(r["prompt"] for r in rows)
    if len(lengths) != 1:
        raise ValueError("The cached token denominator must match.")
    return correct, totals[0], counts, lengths.pop()


def bars(ax, labels, values, total, other_color, ticks):
    ax.set_xlim(0, total)
    ax.set_ylim(-.65, 1.65)
    for y, value in zip((1, 0), values):
        ax.barh(y, total, height=.54, color=other_color, zorder=2)
        ax.barh(y, value, height=.54, color=TEAL, zorder=3)
        ax.text(value / 2, y, str(value), ha="center", va="center",
                color="white", fontsize=15, fontweight="bold", zorder=4)
    ax.set_yticks([1, 0], labels)
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.tick_params(axis="both", length=0, labelsize=10, colors=MUTED, pad=6)
    ax.grid(axis="x", color=GRID, linewidth=.8, zorder=0)
    for side in ax.spines.values():
        side.set_visible(False)


def draw(data, out):
    latest, task_count, hits, prompt_count = measurements(data)
    with plt.rc_context({"font.family": "DejaVu Sans", "text.color": INK, "axes.facecolor": "white"}):
        fig, (left, right) = plt.subplots(1, 2, figsize=(10.9, 3.8), dpi=160)
        fig.subplots_adjust(left=.13, right=.97, bottom=.24, top=.65, wspace=.65)
        fig.text(.04,.91, "Two desks on one local model", fontsize=21, fontweight="bold")
        fig.text(.04,.81, "Qwen3-8B-NVFP4   /   RTX PRO 4000 Blackwell   /   synthetic orders", fontsize=11, color=MUTED)
        left.set_title("Replies using the latest date", loc="left", fontsize=13, fontweight="bold", pad=12)
        right.set_title("Cached input tokens", loc="left", fontsize=13, fontweight="bold", pad=12)
        bars(left, ["Snapshot", "Central"], latest, task_count, RUST, [0,task_count//2,task_count])
        bars(right, ["Same order", "Other order"], hits, prompt_count, PALE, [0,prompt_count//2,prompt_count])
        left.text(0, -.35, "Green = current     Rust = stale", transform=left.transAxes, fontsize=9, color=MUTED)
        right.text(0, -.35, "Green = cache hits     Pale = remaining input", transform=right.transAxes, fontsize=9, color=MUTED)
        fig.savefig(out, facecolor="white", metadata={"Software":"Matplotlib"})
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT/"benchmarks/blackwell.json")
    parser.add_argument("--out", type=Path, default=ROOT/"docs/assets/blackwell-results.png")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    draw(json.loads(args.data.read_text(encoding="utf-8")), args.out)
