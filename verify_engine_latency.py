"""Uninstrumented single-GPU crossover against the unmodified upstream scheduler."""
import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

from office_resident import NativeQwen
from verify_engine import work


def drain(q):
    for _ in range(100):
        if not q.engine.has_unfinished_requests():
            return
        q.step()
    raise RuntimeError("Unsettled native request")


def measure(q, block, index, pressure):
    if not q.engine.reset_prefix_cache():
        raise RuntimeError("Paired start still owns pages")
    case = f"TIME-{block}-{index}"
    begin = time.perf_counter_ns()
    q.submit("old",work(case,"sales",1,"2026-12-04"),max_tokens=40,min_tokens=18)
    first = q.step()
    q.submit("peer",work(case,"procurement",2),max_tokens=48)
    second = q.step()
    if not any(v.request_id=="old" and not v.finished for v in first) or not any(v.request_id=="peer" for v in second):
        raise RuntimeError("Change needs two live model requests")
    q.revise("old")
    if pressure:
        drain(q)
        for n in range(12):
            q.submit("other-"+str(n),work(f"OTHER-{n}","procurement",n+10),max_tokens=1)
            drain(q)
    revised = time.perf_counter_ns()
    _, ids, _ = q.submit("revised",work(case,"sales",1,"2026-12-07"),max_tokens=36)
    first_ns = None
    final = None
    first_cached = None
    for _ in range(100):
        if not q.engine.has_unfinished_requests():
            break
        outputs = q.step()
        returned = time.perf_counter_ns()
        for out in outputs:
            if out.request_id != "revised":
                continue
            choice = out.outputs[0]
            if first_ns is None and choice.token_ids:
                first_ns, first_cached = returned, out.num_cached_tokens
            if out.finished:
                final, text, emitted = returned, choice.text.strip(), list(choice.token_ids)
    if final is None or first_ns is None or "2026-12-07" not in text or "2026-12-04" in text:
        raise RuntimeError("Revised answer absent or incorrect")
    return dict(block=block,index=index,pressure=pressure,prompt=len(ids),cached=first_cached,
                first_ms=(first_ns-revised)/1e6,answer_ms=(final-revised)/1e6,
                scene_ms=(final-begin)/1e6,answer_ids=emitted)


def serve_arm(model, dest, mode, block):
    q = NativeQwen(model,context=1024,blocks=128,native_snapshots=mode=="office")
    try:
        actual = type(q.scheduler).__module__ + "." + type(q.scheduler).__name__
        expected = "office_scheduler.OfficeScheduler" if mode == "office" else "vllm.v1.core.sched.scheduler.Scheduler"
        if actual != expected or getattr(q.scheduler,"observer",None) is not None:
            raise RuntimeError(("Unexpected scheduler or observation hook",actual))
        q.submit("prime",work("PRIME","sales",1,"2026-12-04"),max_tokens=4)
        drain(q)
        indices = list(range(8)) if block == 0 else list(reversed(range(8)))
        rows = [measure(q,block,i,i % 2 == 1) for i in indices]
        dest.write_text(json.dumps(dict(implementation=actual,mode=mode,rows=rows)),encoding="utf-8")
    finally:
        q.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--arm",choices=("stock","office"))
    p.add_argument("--block",type=int,choices=(0,1))
    a=p.parse_args()
    if a.arm:
        serve_arm(a.model,a.out,a.arm,a.block)
        return 0
    a.out.mkdir(parents=True,exist_ok=False)
    arms = {}
    for block,order in enumerate([("stock","office"),("office","stock")]):
        for mode in order:
            dest = a.out / f"timing-{block}-{mode}.json"
            subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--model",str(a.model),"--out",str(dest),
                            "--arm",mode,"--block",str(block)],check=True)
            for row in json.loads(dest.read_text(encoding="utf-8"))["rows"]:
                arms[block,row["index"],mode] = row
    summary = []
    for pressure in (False,True):
        paired=[(arms[b,i,"stock"],arms[b,i,"office"]) for b in (0,1) for i in range(8) if bool(i%2)==pressure]
        row = dict(pressure=pressure,pairs=len(paired),same_greedy_answers=sum(x["answer_ids"]==y["answer_ids"] for x,y in paired))
        for field in ("first_ms","answer_ms","scene_ms","cached"):
            row[field] = dict(stock=statistics.median(x[field] for x,_ in paired),
                              office=statistics.median(y[field] for _,y in paired),
                              median_paired_saved=statistics.median(x[field]-y[field] for x,y in paired))
        summary.append(row)
    (a.out/"result.json").write_text(json.dumps({"timings":summary},indent=2),encoding="utf-8")
    print(json.dumps(summary),flush=True)
    return 0


if __name__=="__main__":
    sys.exit(main())
