"""Recompute office engine measurements from the two public GPU benchmark commands."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median

import numpy as np


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def physical(directory):
    header = read(directory / "result.json")
    block = header["block_tokens"]
    rows = []
    for i in range(1, 7):
        stock, office = [read(directory / f"pair-{i}-{mode}.json") for mode in ("stock", "office")]
        require(stock["pair"] == office["pair"] == i, "Mismatched physical pair")
        for arm in (stock, office):
            require(arm["original_aborted"] and arm["unaffected_uid_count"] == 1, "Old request stayed live or peer changed")
            for branch in arm["branches"].values():
                require(branch["prompt_rows"] + branch["hit"] == branch["prompt"], "Unaccounted prefill rows")
                require(branch["first_position"] == branch["hit"], "First position mismatch")
                require(branch["borrowed"] == branch["first_physical"][:branch["hit"] // block], "Receiver page table mismatch")
        for name in ("peer", "revised"):
            branch = office["branches"][name]
            parent = office["branches"]["old"]
            limit = min(branch["common_with_parent"], branch["prompt"] - 1)
            if name == "peer":
                limit = min(limit, branch["public"], parent["public"])
            require(branch["source"] == "snapshot" and branch["hit"] == limit // block * block, "Incorrect fork boundary")
            require(branch["borrowed"] and branch["borrowed"] == parent["first_physical"][:len(branch["borrowed"])],
                    "Receiver and donor used different physical pages")
        require(stock["revised_tokens"] == office["revised_tokens"] and stock["peer_tokens"] == office["peer_tokens"],
                "Control and candidate generated different answers")
        require(stock["measured_backlog_prefill_rows"] == office["measured_backlog_prefill_rows"], "Unequal competing work")
        revised = office["branches"]["revised"]
        rows.append(dict(pair=i, competing_requests=office["real_backlog_requests"],
                         competitors_hold_snapshots=office["managed_backlog"], competing_rows=office["measured_backlog_prefill_rows"],
                         prompt=revised["prompt"], common_tokens=revised["common_with_parent"], reused=revised["hit"],
                         stock_rows=stock["branches"]["revised"]["prompt_rows"], office_rows=revised["prompt_rows"]))
    require(all(header["gates"].values()), "At least one live engine or desk control failed")
    return dict(pool_pages=header["pool_blocks"], block_tokens=block, revisions=rows,
                same_arrival=header["simultaneous"], desk_gates=read(directory / "desks/verdict.json")["checks"],
                native_aborts=header["desk_native_aborts"])


def vocabulary(directory):
    arms = ("cold", "cold_repeat", "stock_warm", "office_warm")
    rows = []
    for item in read(directory / "distributions.json"):
        edit, paths = item["edit"], item["paths"]
        require(len({p["input_sha256"] for p in paths.values()}) == 1, "Different target prompt")
        with np.load(directory / "distributions" / (edit + ".npz"), allow_pickle=False) as archive:
            arrays = {key: archive[key] for key in arms}
        prob = {}
        for key, arr in arrays.items():
            require(arr.shape == (item["vocab"],) and arr.dtype.str == "<f4", "Wrong vocabulary or precision")
            require(hashlib.sha256(arr.tobytes()).hexdigest() == paths[key]["sha256"], "Array hash mismatch")
            p = np.exp(arr.astype(np.float64))
            mass = math.fsum(p)
            require(abs(mass - 1) < .001, "Invalid distribution")
            prob[key] = p / mass
        distances = {}
        for left, right in (("cold", "cold_repeat"), ("cold", "stock_warm"), ("cold", "office_warm"), ("stock_warm", "office_warm")):
            key = left + "_to_" + right
            delta = np.abs(prob[left] - prob[right])
            tv = math.fsum(delta) / 2
            exact = arrays[left].tobytes() == arrays[right].tobytes()
            reported = item["contrasts"][key]
            require(abs(tv - reported["tv"]) < 1e-10 and exact == reported["equal_fp32_bytes"], "TV or equality mismatch")
            distances[key] = dict(tv=tv, equal_fp32=exact, same_first=paths[left]["token"] == paths[right]["token"])
        rows.append(dict(edit=edit, vocab=item["vocab"], reused=paths["office_warm"]["reused"], contrasts=distances))
    return rows


def timings(directory):
    groups = {}
    for block in (0, 1):
        for mode, cls in (("stock", "vllm.v1.core.sched.scheduler.Scheduler"), ("office", "office_scheduler.OfficeScheduler")):
            arm = read(directory / f"timing-{block}-{mode}.json")
            require(arm["implementation"] == cls, "Wrong timing baseline or candidate class")
            require([r["index"] for r in arm["rows"]] == (list(range(8)) if block == 0 else list(reversed(range(8)))),
                    "Incorrect timing order")
            for row in arm["rows"]:
                require(row["block"] == block and row["pressure"] == bool(row["index"] % 2), "Incorrect timing condition")
                groups[block, row["index"], mode] = row
    results = []
    for pressure in (False, True):
        pairs = [(groups[b,i,"stock"], groups[b,i,"office"]) for b in (0, 1) for i in range(8) if bool(i % 2) == pressure]
        require(all(a["prompt"] == b["prompt"] for a,b in pairs), "Different timing inputs")
        metrics = {}
        for key in ("first_ms", "answer_ms", "scene_ms", "cached"):
            diffs = [a[key] - b[key] for a,b in pairs]
            metrics[key] = dict(stock=median(a[key] for a,b in pairs), office=median(b[key] for a,b in pairs),
                                paired_saved=median(diffs), office_lower=sum(x > 0 for x in diffs))
        results.append(dict(pressure=pressure, pairs=len(pairs), same_greedy=sum(a["answer_ids"] == b["answer_ids"] for a,b in pairs),
                            metrics=metrics, paired_times=[{key: [a[key], b[key]] for key in ("first_ms","answer_ms","scene_ms")}
                                                           for a,b in pairs]))
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controls", type=Path, required=True)
    p.add_argument("--timing", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    data = dict(device="NVIDIA RTX PRO 4000 Blackwell", model="nvidia/Qwen3-8B-NVFP4", vllm="0.18.0",
                physical=physical(args.controls), first_position=vocabulary(args.controls), timing=timings(args.timing))
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
