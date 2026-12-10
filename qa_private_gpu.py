"""Exercise private, cache-off native work through the production process boundary."""

import argparse
import concurrent.futures
import json
import math
import time
from pathlib import Path
from office_compute import ProcessEngine
from office_resident import ResidentOffice


def measure(model, out):
    out.mkdir(parents=True, exist_ok=False)
    first = {}
    raw = []
    started = time.perf_counter_ns()

    def token(run, text):
        first.setdefault(run["id"], time.perf_counter_ns())

    resident = ResidentOffice(
        lambda: ProcessEngine(
            "native",
            str(model),
            dict(context=2048, output_budget=96),
            startup=240,
            step_timeout=30,
        ),
        on_first_text=token,
        wait_ready=False,
        request_timeout=150,
    )
    receipt = {
        "private_cache": "disabled",
        "source": "synthetic",
        "rows": raw,
        "gates": {},
    }
    try:
        resident.ready.result(270)
        receipt["startup_ns"] = time.perf_counter_ns() - started
        for load in (1, 2, 4, 8):

            def one(i):
                k = f"p{load}-{i}"
                date = "2026-06-" + str(11 + i)
                start = time.perf_counter_ns()
                r = dict(
                    id=k,
                    owner="user" + str(i),
                    project="p" + str(i % 2),
                    subject="synthetic-order",
                    version=1,
                    priority="interactive" if i % 2 == 0 else "background",
                    topics=["eta"],
                    question="Reply only with the confirmed date, in YYYY-MM-DD format.",
                    facts=[
                        dict(
                            id=1,
                            topic="eta",
                            author="fixture",
                            audience="private",
                            text="Confirmed delivery " + date,
                        )
                    ],
                )
                text = resident.generate(r, lambda: True)
                end = time.perf_counter_ns()
                return dict(
                    load=load,
                    uid=k,
                    correct=text.strip() == date,
                    observed=text,
                    expected=date,
                    ttft_ns=first[k] - start,
                    end_to_end_ns=end - start,
                )

            with concurrent.futures.ThreadPoolExecutor(load) as pool:
                raw.extend(pool.map(one, range(load)))
        receipt["gates"] = {
            "complete": len(raw) == 15,
            "exact_answers": all(r["correct"] for r in raw),
        }
        receipt["timing"] = {
            str(n): {
                k: {
                    f"p{p}_ms": sorted(r[k] / 1e6 for r in raw if r["load"] == n)[
                        math.ceil(n * p / 100) - 1
                    ]
                    for p in (50, 95, 99)
                }
                for k in ("ttft_ns", "end_to_end_ns")
            }
            for n in (1, 2, 4, 8)
        }
        return 0 if all(receipt["gates"].values()) else 2
    finally:
        try:
            resident.close()
        finally:
            (out / "result.json").write_text(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--model", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    n = a.parse_args()
    raise SystemExit(measure(n.model, n.out))
