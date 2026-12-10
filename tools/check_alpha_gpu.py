"""Recompute the single-card physical, output-quality and HTTP receipts from archived synthetic rows."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from summarize_engine import physical, read, timings, vocabulary


def check(root):
    with (root / "status.tsv").open() as f:
        codes = {r["suite"]: int(r["exit"]) for r in csv.DictReader(f, delimiter="\t")}
    assert codes == {
        k: 0 for k in ("controls", "private", "paired", "timing", "summary")
    }
    summary = read(root / "summary.json")
    for key, derived in (
        ("physical", physical(root / "controls")),
        ("first_position", vocabulary(root / "controls")),
        ("timing", timings(root / "timing")),
    ):
        assert summary[key] == derived, key
    simultaneous = read(root / "controls/same-arrival.json")
    assert (
        simultaneous == summary["physical"]["same_arrival"] and len(simultaneous) == 2
    )
    assert all(
        x["first_forward_uids"] == 2 and x["first_wave_shared_physical_pages"] > 0
        for x in simultaneous
    )
    private = read(root / "private/result.json")
    assert (
        all(private["gates"].values())
        and len({r["uid"] for r in private["rows"]}) == 15
    )
    assert Counter(r["load"] for r in private["rows"]) == {1: 1, 2: 2, 4: 4, 8: 8}
    assert all(
        r["correct"]
        and r["observed"].strip() == r["expected"]
        and 0 < r["ttft_ns"] <= r["end_to_end_ns"]
        for r in private["rows"]
    )
    http = read(root / "http/paired/result.json")
    choices = http["rows"]
    assert (
        len(choices) == 12
        and len(http["pairs"]) == 6
        and http["success"]
        and all(p["identical_initial_prompts"] for p in http["pairs"])
    )
    assert all(
        read(root / "http/paired" / (r["case"] + "-" + r["mode"] + ".json")) == r
        for r in choices
    )
    assert (
        read(root / "http/supervision.json")["ready"]
        and read(root / "http/supervision.json")["exit"] == 0
    )
    assert (
        http["summary"]["central"]["tasks"] == 12
        and http["summary"]["central"]["current_answer"] == 12
    )
    assert (
        http["summary"]["central"]["unrelated_retries"] == 0
        and http["summary"]["snapshot"]["current_answer"] == 6
    )
    return dict(
        physical_pairs=len(summary["physical"]["revisions"]),
        simultaneous=simultaneous,
        vocabulary_conditions=len(summary["first_position"]),
        private_work_items=len(private["rows"]),
        http=http["summary"],
        timing=summary["timing"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    print(json.dumps(check(parser.parse_args().root), indent=2))
