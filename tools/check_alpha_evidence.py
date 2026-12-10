"""Recompute the CPU and browser evidence without loading the application."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path


def check(root):
    read = lambda p: json.loads((root / p).read_text())
    cpu = read("cpu.json")
    assert cpu["seed"] == 7401 and [r["parallel"] for r in cpu["runs"]] == [1, 2, 4, 8]
    for run in cpu["runs"]:
        rows = run["rows"]
        assert len(rows) == 160 and all(
            x["ok"] and x["end_to_end_ns"] == x["queue_ns"] + x["service_ns"]
            for x in rows
        )
        assert (
            len({r["user"] for r in rows}) == 10
            and len({r["project"] for r in rows}) == 2
        )
        static = {}
        for stage in ("initial", "final"):
            a = {
                r["uid"]: r["answer_sha256"]
                for r in rows
                if r["stage"] == stage + "-static"
            }
            b = {
                r["uid"]: r["answer_sha256"]
                for r in rows
                if r["stage"] == stage + "-reactive"
            }
            assert len(a) == 40 and a == b
            static[stage] = a
        for stage, table in run["timings"].items():
            ns = sorted(row["end_to_end_ns"] for row in rows if row["stage"] == stage)
            assert table["n"] == len(ns) == 40
            for p in (50, 95, 99):
                assert table[f"p{p}_ms"] == round(
                    ns[math.ceil(len(ns) * p / 100) - 1] / 1e6, 6
                )
        counts = Counter(run["attempts_by_task"].values())
        assert (
            counts == {1: 30, 2: 10}
            and set(k for k, v in run["attempts_by_task"].items() if v == 2)
            == {
                k
                for k in static["initial"]
                if static["initial"][k] != static["final"][k]
            }
            and run["changed_tasks"] == 10
        )
        assert tuple(
            run[k]
            for k in (
                "reactive_reruns",
                "unrelated_reruns",
                "unauthorized_returns",
                "denials",
                "observed_effects",
                "effect_attempts",
                "static_rereads",
                "model_calls",
            )
        ) == (10, 0, 0, 10, 1, 2, 40, 0)
    browser = read("browser.json")
    assert (
        browser["result"] == "PASS"
        and not browser["console_errors"]
        and not browser["page_errors"]
    )
    for screen in browser["screens"]:
        assert (
            hashlib.sha256((root / screen["file"]).read_bytes()).hexdigest()
            == screen["sha256"]
        )
    tok = read("tokenizer.json")
    assert len(tok["rows"]) == 15 and tok["result"] == "PASS"
    q4 = read("qwen4-tokenizer.json")
    assert q4["status"] == "PASS" and q4["model_forward_count"] == 0
    assert len(q4["rows"]) == 6 and {(r["case"], r["literal"]) for r in q4["rows"]} == {
        (i, literal) for i in range(3) for literal in (False, True)
    }
    assert all(
        r["role_envelope"]
        and r["no_control_in_data"]
        and r["same"]
        and r["native_sha256"] == r["compat_sha256"]
        and r["native_tokens"] == r["compat_tokens"]
        for r in q4["rows"]
    )
    inventory = read("qwen4-layout.json")
    preflight = read("qwen4-preflight.json")
    assert inventory["verified_shards"] == 11 and inventory["indexed_tensors"] == 124267
    assert (
        sum(inventory["by_storage_dtype"].values())
        == sum(inventory["by_name"].values())
        == inventory["payload_bytes"]
    )
    assert (
        inventory["header_bytes"] + inventory["payload_bytes"]
        == inventory["shard_file_bytes"]
    )
    assert preflight["checkpoint_verified"] and preflight["missing_files"] == 0
    assert preflight["forward"] == "NOT_RUN" and not preflight["topology_matches"]
    rec = read("recovery.json")
    assert rec["stale_restore_fenced"] and rec["revoked_read_denied"]
    return {
        "cpu_rows": 640,
        "matched_final_answers": 160,
        "affected_reruns": 40,
        "unrelated_reruns": 0,
        "browser_steps": len(browser["steps"]),
        "tokenizer_rows": len(tok["rows"]),
        "qwen4_tokenizer_rows": len(q4["rows"]),
        "recovery": rec["result"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("evidence", type=Path)
    a = p.parse_args()
    print(json.dumps(check(a.evidence), sort_keys=True))
