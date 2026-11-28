"""Plot the engine measurements produced by summarize_engine.py."""
import json
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D


ROOT = Path(__file__).resolve().parents[1]
NATIVE, OFFICE, INK, GRID = "#536a79", "#087869", "#172f35", "#d9e3e1"


def draw(data, out):
    fig, (left, right) = plt.subplots(1, 2, figsize=(11.2, 4.3))
    fig.subplots_adjust(left=.12, right=.97, bottom=.22, top=.72, wspace=.35)
    fig.text(.05, .91, "What changes when a supplier revises a date?", size=19, color=INK, weight="bold")
    fig.text(.05, .83, "RTX PRO 4000 Blackwell   /   Qwen3-8B-NVFP4   /   automatic prefix caching enabled", size=10.5, color=NATIVE)
    rows = data["physical"]["revisions"]
    groups = [[r for r in rows if r["competing_requests"] == 0], [r for r in rows if r["competitors_hold_snapshots"]]]
    for i, group in enumerate(groups):
        for off, col, key in ((-.17, NATIVE, "stock_rows"), (.17, OFFICE, "office_rows")):
            count = median(r[key] for r in group)
            left.barh(i + off, count, height=.27, color=col, zorder=3)
            left.text(count + 6, i + off, f"{count:g}", va="center", size=10, color=INK)
    left.set_title("Revised input evaluated by the GPU", loc="left", size=13, color=INK, weight="bold")
    left.set_xlabel("Prompt tokens")
    left.set_yticks([0, 1], ["No backlog", "12 other\noffice tasks"])
    left.set_xlim(0, 465)
    left.set_ylim(1.47, -.47)
    left.grid(axis="x", color=GRID)
    left.legend(handles=[Line2D([0],[0],color=NATIVE,lw=6,label="vLLM baseline"),
                         Line2D([0],[0],color=OFFICE,lw=6,label="Office scheduler")],
                loc="lower left", bbox_to_anchor=(-.02,-.45), ncol=2, frameon=False, fontsize=9)

    for i, group in enumerate(data["timing"]):
        a, b = (i * 2.65, i * 2.65 + 1)
        pairs = [p["first_ms"] for p in group["paired_times"]]
        for x,y in pairs:
            right.plot([a,b], [x,y], color="#a5b5b9", lw=1, alpha=.75, zorder=1)
            right.scatter([a,b], [x,y], color=[NATIVE,OFFICE], s=12, zorder=2)
        meds = [median(p[k] for p in pairs) for k in range(2)]
        for xpos, m, color in zip((a,b), meds, (NATIVE,OFFICE)):
            right.scatter(xpos, m, marker="D", s=47, color=color, edgecolor="white", zorder=3)
            right.text(xpos, m + .65, f"{m:.1f}", color=INK, ha="center", va="bottom", size=10, weight="bold")
    right.set_title("First output token at the local host", loc="left", size=13, color=INK, weight="bold")
    right.set_xticks([0,1,2.65,3.65],["vLLM", "Office", "vLLM", "Office"])
    right.set_xlim(-.48,4.13)
    right.set_ylim(0, max(max(p["first_ms"]) for group in data["timing"] for p in group["paired_times"]) + 3.2)
    right.set_ylabel("Milliseconds")
    right.text(.21, -.26, "No backlog", transform=right.transAxes, ha="center", size=9, color=NATIVE)
    right.text(.80, -.26, "12 other office tasks", transform=right.transAxes, ha="center", size=9, color=NATIVE)
    right.grid(axis="y", color=GRID)
    for ax in (left,right):
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.tick_params(length=0, labelsize=9, colors=INK)
    fig.savefig(out, dpi=160, facecolor="white", metadata={"Software":"Matplotlib"})
    plt.close(fig)


if __name__ == "__main__":
    draw(json.loads((ROOT / "benchmarks/engine-snapshots.json").read_text(encoding="utf-8")),
         ROOT / "docs/assets/engine-snapshots.png")
