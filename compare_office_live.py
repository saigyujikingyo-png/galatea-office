"""Run two-desk interventions against one local model, with the same visible initial inputs.

First response packets are held at the receiver to produce a reproducible order.
This is a correctness comparison. Its clocks are not deployment latency benchmarks.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
import time


def digest(payload):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def arm(out, case, affected, mode, base, model):
    from central import Central
    from demo import await_state, issue, mail, update
    from inference import LocalChat, messages
    from office import desks, request

    actors = ("sales", "procurement")
    topics = {actor: "eta" if i < affected else "process" for i, actor in enumerate(actors)}
    question = "请只回答已提供的交货日期，格式 YYYY-MM-DD。"
    lock = threading.Lock()
    started, release = threading.Event(), threading.Event()
    seen, events, initial = set(), [], {}

    def on_text(run, piece):
        first = run["version"] == 1
        actor = run["owner"]
        with lock:
            events.append({"actor": actor, "version": run["version"],
                           "first_text": piece, "ns": time.monotonic_ns()})
            if first:
                initial[actor] = digest(messages(run))
                seen.add(actor)
                if len(seen) == len(actors):
                    started.set()
        if first and not release.wait(45):
            raise TimeoutError("Receiver did not receive both first packets.")

    engine = LocalChat(base, model, 75, True, on_text)
    central = Central(out / f"{case}-{mode}.sqlite", engine, workers=2)
    answers = {}
    joined = None
    try:
        with desks(central, 0, 0) as ports, ThreadPoolExecutor(2) as pool:
            buyer = ports["procurement"]
            old = update(buyer, "eta", "已确认交货日期 2026-12-04", confirmed=True, case=case)
            stable = update(buyer, "process", "单独工序已确认交货日期 2026-12-20", confirmed=True, case=case)

            def independent(actor):
                code, facts = request(ports[actor], "/v1/facts?case=" + case)
                if code != 200:
                    raise ValueError((code, facts))
                topic = topics[actor]
                run = {"version": 1, "subject": case, "owner": actor, "question": question,
                       "topics": [topic], "facts": [f for f in facts if f["topic"] == topic]}
                text = engine.generate(run, lambda: True)
                return {"answer": text, "sources": [f["id"] for f in run["facts"]],
                        "attempts": 1, "completed_ns": time.monotonic_ns()}

            try:
                if mode == "isolated":
                    jobs = {a: pool.submit(independent, a) for a in actors}
                else:
                    pending = {a: pool.submit(issue, ports[a], "ask", case=case, text=question,
                                              topics=[topics[a]], wait=True, confirmation=None) for a in actors}
                    jobs = {a: p.result(10)["task"] for a, p in pending.items()}
                if not started.wait(45):
                    if mode == "isolated":
                        for job in jobs.values():
                            if job.done():
                                job.result()
                    raise TimeoutError("Two distinct first-content packets were not observed.")
                new = update(buyer, "eta", "改期并确认交货日期 2026-12-11", expected=old,
                             confirmed=True, case=case)
                joined = time.monotonic_ns()
            finally:
                release.set()
            for actor, job in jobs.items():
                if mode == "isolated":
                    answers[actor] = job.result(90)
                else:
                    receipt = await_state(ports[actor], job, "answered")
                    inbox = mail(ports[actor], job)
                    if len(inbox) != 1:
                        raise ValueError(f"Expected one delivery, got {len(inbox)}.")
                    answers[actor] = {"answer": inbox[0]["text"], "sources": inbox[0]["evidence"],
                                      "attempts": len(receipt["attempts"]),
                                      "states": [a["state"] for a in receipt["attempts"]],
                                      "observed_published_ns": time.monotonic_ns()}
            for actor, row in answers.items():
                is_affected = topics[actor] == "eta"
                row["affected"] = is_affected
                row["dates"] = re.findall(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", row["answer"])
                row["latest_correct"] = set(row["dates"]) == {"2026-12-11" if is_affected else "2026-12-20"}
                row["stale_date_present"] = "2026-12-04" in row["dates"]
                row["source_current"] = row["sources"] == [new if is_affected else stable]
    finally:
        release.set()
        central.stop()
    return {"case": case, "mode": mode, "affected": affected, "first_packets": events,
            "initial_prompt_sha": initial, "event_ack_ns": joined, "answers": answers}


def run(args):
    sys.path.insert(0, str(args.source.resolve()))
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out/"INDEX.md").write_text("Two real clients, synthetic dates, local model only. Receiver barrier after two first content packets.\n", encoding="utf-8")
    result = {"rows": [], "pairs": [], "success": False}
    try:
        for repetition, order in enumerate([("isolated", "central"), ("central", "isolated")]):
            for affected in (0, 1, 2):
                pair = []
                case = f"Atlas-R{repetition}-G{affected}"
                for mode in order:
                    row = arm(args.out, case, affected, mode, args.base_url, args.model)
                    result["rows"].append(row)
                    pair.append(row)
                    (args.out/f"{case}-{mode}.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
                result["pairs"].append({"case": case, "identical_initial_prompts":
                                        pair[0]["initial_prompt_sha"] == pair[1]["initial_prompt_sha"]})
        candidates = [a for r in result["rows"] if r["mode"] == "central" for a in r["answers"].values()]
        references = [a for r in result["rows"] if r["mode"] == "isolated" for a in r["answers"].values()]
        result["summary"] = {key: {"tasks": len(arm_rows),
                                   "affected": sum(a["affected"] for a in arm_rows),
                                   "current_answer": sum(a["latest_correct"] for a in arm_rows),
                                   "stale_sent": sum(a["stale_date_present"] for a in arm_rows),
                                   "extra_attempts": sum(a["attempts"]-1 for a in arm_rows),
                                   "unrelated_retries": sum(a["attempts"]-1 for a in arm_rows if not a["affected"])}
                             for key, arm_rows in (("central", candidates), ("snapshot", references))}
        result["success"] = all(p["identical_initial_prompts"] for p in result["pairs"]) and all(
            a["source_current"] and a["latest_correct"] and a["attempts"] == 1+int(a["affected"])
            for a in candidates)
    finally:
        with (args.out/"result.json").open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({"success": result["success"], "summary": result.get("summary")}, ensure_ascii=False))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--base-url", default="http://127.0.0.1:18984/v1")
    p.add_argument("--model", default="office-qwen-nvfp4")
    raise SystemExit(run(p.parse_args()))

