"""Paired native runner controls for shared office requests. Run inside the pinned vLLM image."""
import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

from demo import run as desk_demo
from office_resident import NativeQwen, ResidentOffice


def work(case, desk, task, date=None):
    notes = " ".join(f"Lot {n} passed its receipt check." for n in range(25))
    facts = [dict(id=1, topic="brief", audience="team", author="procurement", confirmed=True,
                  text=notes + " There are exactly 18 units in this order.")]
    if date:
        facts.append(dict(id=2 if date.endswith("04") else 3, topic="eta", audience="team",
                          author="procurement", confirmed=True, text="Confirmed shipping date " + date))
    question = ("Return only the confirmed shipping date as YYYY-MM-DD." if date else
                "Write one sentence stating that this order contains 18 units.")
    return dict(id=task, owner=desk, subject=case, facts=facts,
                question=question, topics=[f["topic"] for f in facts])


def prefix_length(left, right):
    return next((i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]), min(len(left), len(right)))


def arm(q, mode, pressure, pair, managed_backlog=False):
    scheduler = q.scheduler
    if scheduler.requests or not q.engine.reset_prefix_cache():
        raise RuntimeError("Previous arm still owns pages or requests")
    scheduler.mode = mode
    events, names, inputs, public_ends, answers, histories = [], {}, {}, {}, {}, {}
    scheduler.observer = events.append
    case = f"ORDER-{pair}"

    def submit(label, job, **options):
        uid, ids, public = q.submit(label, job, **options)
        names[uid], inputs[label], public_ends[label] = label, ids, public

    def tick():
        for item in q.step():
            choice = item.outputs[0]
            histories[item.request_id] = list(choice.token_ids)
            if item.finished:
                answers[item.request_id] = choice.text.strip()

    def drain(limit=220):
        for _ in range(limit):
            if not q.engine.has_unfinished_requests():
                return
            tick()
        raise RuntimeError("Native requests did not drain")

    submit("old", work(case, "sales", 1, "2026-12-04"), min_tokens=18, max_tokens=40)
    tick()
    submit("peer", work(case, "procurement", 2), max_tokens=48)
    tick()
    if not histories.get("old") or "old" in answers or not histories.get("peer"):
        raise RuntimeError("Both live requests must produce a token before the change")
    q.revise("old")
    if names and any(names.get(uid) == "old" for uid in scheduler.requests):
        raise RuntimeError("Old native UID still running after cancellation")
    steps_at_abort = len(events)
    if pressure:
        drain()
        # Identical independent backlog in both arms, distinct native cache salts.
        for n in range(12):
            submit(f"backlog-{n}", work(f"OTHER-{n}", "procurement", n + 10), managed=managed_backlog, max_tokens=1)
            drain()
    submit("revised", work(case, "sales", 1, "2026-12-07"), max_tokens=36)
    drain()
    scheduler.observer = None
    by_name = {key: [] for key in ("old", "peer", "revised")}
    for row in events:
        label = names[row["uid"]]
        if label in by_name:
            by_name[label].append({k: v for k, v in row.items() if k != "uid"})
    branches = {}
    for label, rows in by_name.items():
        first = rows[0]
        source, found, hit = first["lookup"]
        if first["physical_blocks"][:len(found)] != list(found) or first["start"] != hit:
            raise RuntimeError("Reported prefix did not match the actual worker block table and token position")
        if sum(r["prompt_rows"] for r in rows) + hit != len(inputs[label]):
            raise RuntimeError("Prompt rows do not reconcile")
        branches[label] = dict(prompt=len(inputs[label]), public=public_ends[label], hit=hit,
                               source=source, prompt_rows=sum(r["prompt_rows"] for r in rows),
                               first_physical=list(first["physical_blocks"]), borrowed=list(found),
                               first_position=first["start"], completed_steps=len(rows))
    for label in ("peer", "revised"):
        b = branches[label]
        b["same_parent_page_ids"] = list(b["borrowed"]) == branches["old"]["first_physical"][:len(b["borrowed"])]
        b["common_with_parent"] = prefix_length(inputs["old"], inputs[label])
    if any(names[r["uid"]] == "old" for r in events[steps_at_abort:]):
        raise RuntimeError("Aborted UID completed another forward")
    if not ("2026-12-07" in answers["revised"] and "2026-12-04" not in answers["revised"] and "18" in answers["peer"]):
        raise ValueError(("office answers", answers["revised"], answers["peer"]))
    return dict(mode=mode, pressure=pressure, pair=pair, managed_backlog=managed_backlog, branches=branches,
                real_backlog_requests=12 if pressure else 0,
                measured_backlog_prefill_rows=sum(r["prompt_rows"] for r in events if names[r["uid"]].startswith("backlog-")),
                original_aborted=True, unaffected_uid_count=1, revised_tokens=histories["revised"],
                peer_tokens=histories["peer"], revised_text=answers["revised"], peer_text=answers["peer"],
                leased_refs_at_end=scheduler.pages.refs)


def simultaneous(q, mode):
    if not q.engine.reset_prefix_cache():
        raise RuntimeError("Cold simultaneous pair requires empty pages")
    q.scheduler.mode = mode
    frame, events = 0, []
    q.scheduler.observer = lambda row: events.append((frame,row))
    try:
        submitted=set()
        for desk in ("sales", "procurement"):
            internal,_,_=q.submit(desk,work("SAME-ARRIVAL",desk,desk,"2026-12-04"),max_tokens=24)
            submitted.add(internal)
        answers = {}
        while q.engine.has_unfinished_requests() and frame < 30:
            frame += 1
            for out in q.step():
                if out.finished:
                    answers[out.request_id] = out.outputs[0].text.strip()
        if len(answers) != 2 or any("2026-12-04" not in a for a in answers.values()):
            raise RuntimeError(("Simultaneous pair did not finish correctly",answers))
        first = [row for idx,row in events if idx == 1]
        shared = 0
        if len(first) == 2:
            shared = prefix_length(first[0]["physical_blocks"], first[1]["physical_blocks"])
        if len(first) != 2 or len(submitted)!=2 or {row["uid"] for row in first} != submitted or shared < 1:
            raise RuntimeError("Missing simultaneous pair or common first-wave physical page")
        return dict(mode=mode, first_forward_uids=len(first),
                    prefill_rows=sum(row["prompt_rows"] for _,row in events),
                    first_wave_shared_physical_pages=shared, answers=answers)
    finally:
        q.scheduler.observer = None


def distribution_controls(q, directory):
    """Same complete target input, four execution paths, no sampling after the first position."""
    import numpy as np
    directory.mkdir()
    vocab = q.engine.model_config.get_vocab_size()
    results = []

    def sample(label, run, measured):
        events = []
        q.scheduler.observer = events.append
        uid, ids, public = q.submit(label, run, max_tokens=1, full_distribution=measured)
        try:
            out = None
            for _ in range(16):
                for item in q.step():
                    if item.request_id == label and item.finished:
                        out = item.outputs[0]
                if out is not None:
                    break
            if out is None or not events or events[-1]["uid"] != uid:
                raise RuntimeError("No matching native first-position completion")
        finally:
            q.scheduler.observer = None
        if not measured:
            return ids
        values = out.logprobs[0]
        if len(values) != vocab or min(values) != 0 or max(values) != vocab - 1:
            raise RuntimeError(f"Incomplete model vocabulary: {len(values)}/{vocab}")
        row = np.array([values[i].logprob for i in range(vocab)], dtype="<f4")
        if np.isnan(row).any() or np.isposinf(row).any():
            raise ValueError("Nonfinite first-position distribution")
        probability = np.exp(row.astype(np.float64))
        mass = float(probability.sum())
        if abs(mass - 1) > .001:
            raise ValueError(f"First-position probability mass {mass}")
        return row, dict(token=int(out.token_ids[0]), input_sha256=hashlib.sha256(np.array(ids,dtype="<i4").tobytes()).hexdigest(),
                         public_tokens=public, input_tokens=len(ids), reused=events[0]["start"],
                         lookup=events[0]["lookup"][0], mass=mass, sha256=hashlib.sha256(row.tobytes()).hexdigest())

    for edit in ("early_team_fact", "late_team_fact", "private_question", "different_case"):
        parent = work("PROBE", "sales", 11, "2026-12-04")
        target = copy.deepcopy(parent)
        if edit == "early_team_fact":
            target["facts"][0]["text"] = target["facts"][0]["text"].replace("Lot 0", "Zone 0", 1)
        elif edit == "late_team_fact":
            target["facts"][1]["text"] = "Confirmed shipping date 2026-12-27"
        elif edit == "private_question":
            target["question"] = "Return only the number of units."
        else:
            target["subject"] = "UNRELATED"
        records, arrays = {}, {}
        for configuration in ("cold", "cold_repeat", "stock_warm", "office_warm"):
            if not q.engine.reset_prefix_cache():
                raise RuntimeError("Could not isolate comparison arm")
            q.scheduler.mode = "office" if configuration == "office_warm" else "stock"
            if configuration.endswith("warm"):
                sample("donor", parent, False)
            values, info = sample("target", target, True)
            records[configuration], arrays[configuration] = info, values
        if len({r["input_sha256"] for r in records.values()}) != 1:
            raise ValueError("Comparison arms received different target tokens")
        contrasts = {}
        for base, alt in (("cold","cold_repeat"), ("cold","stock_warm"), ("cold","office_warm"), ("stock_warm","office_warm")):
            a, b = arrays[base], arrays[alt]
            pa, pb = np.exp(a.astype(np.float64)), np.exp(b.astype(np.float64))
            pa /= pa.sum()
            pb /= pb.sum()
            contrasts[base + "_to_" + alt] = dict(tv=float(np.abs(pa-pb).sum()/2), max_probability_delta=float(np.abs(pa-pb).max()),
                equal_fp32_bytes=bool(a.tobytes()==b.tobytes()), same_sampled_first=records[base]["token"]==records[alt]["token"])
        np.savez_compressed(directory / (edit+".npz"), **arrays)
        results.append(dict(edit=edit, vocab=vocab, paths=records, contrasts=contrasts))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []

    def load():
        engine = NativeQwen(args.model, context=1024, blocks=128, distribution_probe=True)
        try:
            for pair, pressure, order in ((1, False, ("stock", "office")), (2, False, ("office", "stock")),
                                          (3, True, ("stock", "office")), (4, True, ("office", "stock")),
                                          (5, True, ("stock", "office")), (6, True, ("office", "stock"))):
                for mode in order:
                    row = arm(engine, mode, pressure, pair, managed_backlog=pair >= 5)
                    (args.out / f"pair-{pair}-{mode}.json").write_text(json.dumps(row), encoding="utf-8")
                    rows.append(row)
            arrivals = [simultaneous(engine,mode) for mode in ("stock","office")]
            (args.out/"same-arrival.json").write_text(json.dumps(arrivals),encoding="utf-8")
            distributions = distribution_controls(engine,args.out / "distributions")
            (args.out / "distributions.json").write_text(json.dumps(distributions,indent=2),encoding="utf-8")
            if not engine.engine.reset_prefix_cache() or engine.scheduler.pages.refs:
                raise RuntimeError("Explicit reset failed to return all leases")
            engine.scheduler.mode = "office"
            return engine
        except BaseException:
            engine.close()
            raise

    native_aborts = []
    resident = ResidentOffice(load, on_abort=lambda job: native_aborts.append(
        {"task":job["id"],"version":job["version"],"committed_signal":job["_revoked"].is_set()}), wait_ready=False)
    try:
        # This offline fixture performs all probe pairs inside load, before desk work begins.
        resident.ready.result(timeout=1200)
        def use_real_engine(on_first_text):
            resident.on_first_text = on_first_text
            return resident
        desk = desk_demo(args.out / "desks", None, None, True, use_real_engine)
    finally:
        resident.close()
    comparisons = []
    for i in range(0, len(rows), 2):
        arms = {r["mode"]: r for r in rows[i:i+2]}
        stock, office = arms["stock"], arms["office"]
        revised = office["branches"]["revised"]
        peer = office["branches"]["peer"]
        comparisons.append(dict(pair=office["pair"], pressure=office["pressure"], managed_backlog=office["managed_backlog"],
            stock_rows=stock["branches"]["revised"]["prompt_rows"], office_rows=revised["prompt_rows"],
            corrected_prompt=revised["prompt"], corrected_shared=revised["hit"], peer_shared=peer["hit"],
            revised_native_fork=revised["source"] == "snapshot" and revised["hit"] > 0 and revised["same_parent_page_ids"],
            peer_native_fork=peer["source"] == "snapshot" and peer["hit"] > 0 and peer["same_parent_page_ids"],
            max_legal_reuse=(revised["common_with_parent"] // 16) * 16,
            stock_backlog_rows=stock["measured_backlog_prefill_rows"], office_backlog_rows=office["measured_backlog_prefill_rows"],
            same_revised_greedy_tokens=stock["revised_tokens"] == office["revised_tokens"],
            same_peer_greedy_tokens=stock["peer_tokens"] == office["peer_tokens"]))
    distributions = json.loads((args.out / "distributions.json").read_text(encoding="utf-8"))
    same_execution = [r["contrasts"]["stock_warm_to_office_warm"] for r in distributions]
    gates = dict(physical_forks=all(r["peer_native_fork"] and r["revised_native_fork"] for r in comparisons),
                 pressure_saves_prefill=all(r["stock_rows"] > r["office_rows"] for r in comparisons if r["pressure"]),
                 affected_boundary=all(r["corrected_shared"] == r["max_legal_reuse"] for r in comparisons),
                 corrected_answers=all(desk["office_answer_checks"].values()),
                 desk_workflow=all(desk["checks"].values()), leases_returned=True,
                 live_commit_reached_native_abort=any(a["committed_signal"] for a in native_aborts),
                 warm_full_vocabulary_bitwise=all(row["equal_fp32_bytes"] for row in same_execution),
                 different_case_no_snapshot=distributions[-1]["paths"]["office_warm"]["reused"] == 0)
    result = dict(pool_blocks=128, block_tokens=16, comparisons=comparisons, gates=gates,
                  simultaneous=json.loads((args.out/"same-arrival.json").read_text(encoding="utf-8")),
                  desk_native_aborts=native_aborts, vocab=distributions[0]["vocab"])
    (args.out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result), flush=True)
    return 0 if all(gates.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
