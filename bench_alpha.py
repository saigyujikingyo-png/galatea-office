"""Seeded CPU equal-answer replay. Emits raw samples and reconstructible summaries."""

import argparse
import hashlib
import io
import json
import math
import platform
import random
import resource
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from central import Rejected
from inference import Extractive
from office_authority import Office
from office_tools import LocalFixtureSink
from office_web import demo_seed


def pct(samples):
    s = sorted(samples)
    return (
        {
            "n": len(s),
            **{
                f"p{p}_ms": round(s[math.ceil(len(s) * p / 100) - 1], 6)
                for p in (50, 95, 99)
            },
        }
        if s
        else {"n": 0}
    )


def run_one(root, parallel):
    a = Office(root, workers=parallel)
    try:
        identities = list(demo_seed(a))
        groups = [("atlas", "alice", identities[:5]), ("birch", "jo", identities[5:])]
        docs = {}
        expected = {}

        def pub(actor, doc, title, text, head):
            v = a.draft(
                actor, doc, io.BytesIO(text.encode()), head, "fixture", title + "d"
            )["draft"]
            a.review(actor, doc, v, title + "r")
            return a.publish(actor, doc, v, head, title + "p")["version"]

        for project, admin, users in groups:
            for j in (0, 1):
                title = project + str(j)
                d = a.create(admin, project, title, title)["doc"]
                docs[project, j] = d
                expected[d] = [
                    pub(admin, d, title, "initial-" + title, None),
                    "initial-" + title,
                ]
                for user in users:
                    a.rule(
                        admin,
                        d,
                        "p:" + user,
                        "read",
                        True,
                        None,
                        "grant" + user + str(j),
                    )
        roster = []
        for n in range(40):
            project, admin, users = groups[n % 2]
            u = users[(n // 2) % 5]
            d = docs[project, (n // 10) % 2]
            roster.append(dict(uid="task-%03d" % n, user=u, d=d, project=project))
        random.Random(7401).shuffle(roster)

        def sample(row, stage, fn):
            enq = time.perf_counter_ns()

            def work():
                start = time.perf_counter_ns()
                value = fn()
                end = time.perf_counter_ns()
                return {
                    **{k: v for k, v in row.items() if k in ("uid", "user", "project")},
                    "stage": stage,
                    "queue_ns": start - enq,
                    "service_ns": end - start,
                    "end_to_end_ns": end - enq,
                    "answer_sha256": hashlib.sha256(value.encode()).hexdigest(),
                    "ok": value == expected[row["d"]][1],
                }

            return pool.submit(work)

        def static(r):
            with a.cv:
                v = a.version(r["user"], r["d"])["id"]
            body = a.read(r["user"], r["d"], v).decode()
            # Same deterministic evidence transformation as the B task.
            run = dict(
                subject=r["project"],
                owner=r["user"],
                question="read",
                topics=["document"],
                facts=[
                    dict(
                        id=v,
                        topic="document",
                        author="formal",
                        audience="private",
                        text=body,
                    )
                ],
            )
            return Extractive().generate(run, lambda: True).split("] ", 1)[1]

        def reactive(r):
            with a.cv:
                valid = a.cv.wait_for(
                    lambda: a.report(r["user"], r["task"])["state"] == "answered", 10
                )
                if not valid:
                    raise TimeoutError("Missing committed result")
                m = next(
                    x
                    for x in reversed(a.messages(r["user"]))
                    if x["task"] == r["task"] and x["text"]
                )
                return m["text"].split("] ", 1)[1]

        raw = []
        started = time.perf_counter_ns()
        cpu = time.process_time_ns()
        with ThreadPoolExecutor(parallel) as pool:
            raw.extend(
                f.result()
                for f in [
                    sample(r, "initial-static", lambda r=r: static(r)) for r in roster
                ]
            )
            for r in roster:
                r["task"] = a.watch(
                    r["user"], r["d"], "read", "latest", None, [], 3600, 8, r["uid"]
                )["task"]
            raw.extend(
                f.result()
                for f in [
                    sample(r, "initial-reactive", lambda r=r: reactive(r))
                    for r in roster
                ]
            )
            changed = docs["atlas", 0]
            v = pub("alice", changed, "rev", "updated-atlas", expected[changed][0])
            expected[changed] = [v, "updated-atlas"]
            # Alternate arm read order across repetitions. Latencies measure the indicated client operation.
            arms = [("final-static", static), ("final-reactive", reactive)]
            if parallel in (2, 8):
                arms.reverse()
            for stage, fn in arms:
                raw.extend(
                    f.result()
                    for f in [sample(r, stage, lambda r=r: fn(r)) for r in roster]
                )
        with a.cv:
            attempts = {
                r["uid"]: a.one(
                    "SELECT count(*) FROM attempts WHERE task=?", (r["task"],)
                )[0]
                for r in roster
            }
            corrections = a.one("SELECT count(*) FROM mail WHERE kind='correction'")[0]
        unrelated = sum(attempts[r["uid"]] - 1 for r in roster if r["d"] != changed)
        impacted = sum(r["d"] == changed for r in roster)
        unexpected = 0
        denied = 0
        for _, _, users in groups:
            for u in users:
                other = docs["birch" if u in identities[:5] else "atlas", 0]
                try:
                    a.read(u, other)
                    unexpected += 1
                except Rejected:
                    denied += 1
        sink = LocalFixtureSink(root / "simulator")
        p = a.propose(
            "alice",
            changed,
            v,
            "fixture:inbox",
            "test",
            "synthetic",
            a.now() + 120,
            "effect",
        )
        a.approve("alice", p["proposal"], p["digest"], "approve")
        receipts = [
            a.deliver("alice", p["proposal"], p["digest"], sink) for _ in range(2)
        ]
        effects = len(list(sink.root.iterdir()))
        result = {
            "parallel": parallel,
            "subjects": len(identities),
            "projects": len(groups),
            "tasks": len(roster),
            "rows": raw,
            "attempts_by_task": attempts,
            "changed_tasks": impacted,
            "revisions": corrections,
            "static_rereads": len(roster),
            "reactive_reruns": sum(attempts.values()) - len(roster),
            "unrelated_reruns": unrelated,
            "unauthorized_returns": unexpected,
            "denials": denied,
            "approvals": 1,
            "effect_attempts": 2,
            "observed_effects": effects,
            "same_receipt": receipts[0] == receipts[1],
            "wall_ms": (time.perf_counter_ns() - started) / 1e6,
            "cpu_ms": (time.process_time_ns() - cpu) / 1e6,
            "rss_highwater_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "disk_bytes": sum(x.stat().st_size for x in root.rglob("*") if x.is_file()),
            "model_calls": 0,
            "model_tokens": None,
            "energy": None,
        }
        result["timings"] = {
            label: pct([x["end_to_end_ns"] / 1e6 for x in raw if x["stage"] == label])
            for label in sorted({x["stage"] for x in raw})
        }
        result["passed"] = (
            all(x["ok"] for x in raw)
            and unrelated == unexpected == 0
            and corrections == impacted
            and effects == 1
            and result["same_receipt"]
        )
        return result
    finally:
        a.stop()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as root:
        runs = [run_one(Path(root) / ("sample" + str(n)), n) for n in (1, 2, 4, 8)]
    evidence = {
        "fixture": "alpha CPU equal-answer v1",
        "seed": 7401,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "machine": platform.machine(),
        "arms": {
            "A": "static deterministic reread",
            "B": "reactive deterministic Central",
            "C": "separate native gate",
        },
        "runs": runs,
    }
    with args.out.open("x") as f:
        json.dump(evidence, f, indent=2)
        f.write("\n")
    for r in runs:
        print(
            r["parallel"],
            r["passed"],
            r["reactive_reruns"],
            r["unrelated_reruns"],
            r["timings"]["final-reactive"],
        )
    return int(not all(r["passed"] for r in runs))


if __name__ == "__main__":
    raise SystemExit(main())
