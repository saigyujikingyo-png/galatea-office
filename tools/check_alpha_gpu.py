"""Recompute the single-card physical, output-quality and HTTP receipts from archived synthetic rows."""

import argparse
import csv
import gzip
import re
import hashlib
import json
import math
from statistics import median
from collections import Counter
from pathlib import Path

from summarize_engine import physical, read, timings, vocabulary


def latency_quantiles(root):
    def q(values):
        v = sorted(values)
        return {
            "n": len(v),
            "p50": median(v),
            "p95": v[math.ceil(0.95 * len(v)) - 1],
            "p99": v[math.ceil(0.99 * len(v)) - 1],
        }

    results = {}
    for mode in ("stock", "office"):
        rows = [
            r
            for b in (0, 1)
            for r in read(root / f"timing/timing-{b}-{mode}.json")["rows"]
        ]
        for pressure in (False, True):
            rs = [r for r in rows if r["pressure"] == pressure]
            assert len(rs) == 8 and all(len(r["answer_ids"]) > 1 for r in rs)
            stats = {
                k: q([r[k] for r in rs])
                for k in ("first_ms", "answer_ms", "scene_ms", "prompt", "cached")
            }
            stats["emitted_tokens"] = q([len(r["answer_ids"]) for r in rs])
            stats["postfirst_ms_per_emitted_token"] = q(
                [
                    (r["answer_ms"] - r["first_ms"]) / (len(r["answer_ids"]) - 1)
                    for r in rs
                ]
            )
            results[f"{mode}-{'pressure' if pressure else 'hot'}"] = stats
    return results


def legacy(root):
    rows = read(root / "prefix/result.json")["rows"]
    assert len(rows) == 6 and all(
        r["answer"].strip() == "18" and len(r["prompt_token_ids"]) == r["prompt_tokens"]
        for r in rows
    )
    assert [
        r["reported_cached_tokens"] for r in rows if r["condition"] == "shared"
    ] == [448, 448]
    assert [
        r["reported_cached_tokens"] for r in rows if r["condition"] == "different_case"
    ] == [64, 64]
    for name, expected in read(root / "manifest.json")["files_sha256"].items():
        src = (root / name).resolve()
        assert (
            src.is_relative_to(root.resolve())
            and hashlib.sha256(src.read_bytes()).hexdigest() == expected
        )
    for suite in ("prefix", "kernels"):
        supervisor = read(root / suite / "supervision.json")
        assert supervisor["ready"] and supervisor["exit"] == 0
    kernel = read(root / "kernels/result.json")
    with gzip.open(root / "kernels/events.json.gz", "rt", encoding="utf-8") as f:
        events = json.load(f)
    assert all(e["duration_us"] > 0 for e in events)
    assert all(
        sum(1 for e in events if e["trace"] == r["trace"]) == r["events"]
        for r in kernel["traces"]
    )
    names = Counter(
        e["symbol"]
        for e in events
        if re.search(r"e2m1|nvfp4|nv_float4|float4_e2", e["symbol"], re.I)
        and re.search(
            r"gemm|matmul|block_scaled_mma|blockscaledmma|blockscaledmm",
            e["symbol"],
            re.I,
        )
    )
    assert (
        names == kernel["matched_gpu_kernel_names"]
        and sum(names.values()) == kernel["explicit_fp4_gemm_events"] > 0
    )
    return dict(
        prefix_requests=len(rows),
        gpu_kernel_events=len(events),
        explicit_fp4_gemm=sum(names.values()),
    )


def check(root):
    if (root / "manifest.json").exists():
        for name, expected in read(root / "manifest.json")["files_sha256"].items():
            source = (root / name).resolve()
            assert (
                source.is_relative_to(root.resolve())
                and hashlib.sha256(source.read_bytes()).hexdigest() == expected
            )
    tails = latency_quantiles(root)
    if (root / "latency-quantiles.json").exists():
        assert read(root / "latency-quantiles.json") == tails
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
        latency_quantiles=tails,
        legacy=legacy(root / "legacy") if (root / "legacy").exists() else None,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    print(json.dumps(check(parser.parse_args().root), indent=2))
