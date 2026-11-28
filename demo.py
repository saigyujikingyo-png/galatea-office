"""Exercise a completed and a pending office task via two real localhost clients."""
import argparse
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from central import Central
from inference import Extractive, LocalChat
from office import desks, request


QUESTION = "请只输出当前已确认的交货日期和数量，格式 YYYY-MM-DD|件数。不要输出旧日期。"


def issue(port, op, **body):
    data = dict(op=op, id=uuid.uuid4().hex, **body)
    code, response = request(port, "/v1/command", data)
    if code != 200:
        raise ValueError((code, response))
    return response


def update(port, topic, text, expected=0, confirmed=False, scope="team", case="O7"):
    return issue(port, "say", case=case, scope=scope, topic=topic, text=text,
                 expected=expected, confirmed=confirmed)["event"]


def task(port, case="O7"):
    return issue(port, "ask", case=case, text=QUESTION, topics=["qty", "eta"],
                 wait=True, confirmation={"topic": "eta", "author": "procurement"})["task"]


def await_state(port, job, want):
    end = time.monotonic() + 120
    while time.monotonic() < end:
        status, data = request(port, f"/v1/tasks/{job}")
        if status != 200 or data["state"] == "failed":
            raise RuntimeError(data)
        if data["state"] == want:
            return data
        time.sleep(0.025)
    raise TimeoutError((job, want))


def mail(port, job):
    return [m for m in request(port, "/v1/inbox")[1] if m["task"] == job]


@contextmanager
def service(db, engine):
    central = Central(db, engine, workers=2)
    try:
        with desks(central, 0, 0) as p:
            yield p["sales"], p["procurement"]
    finally:
        central.stop()


def check_answer(mail_item, day, units, banned):
    text = mail_item["text"]
    return (day in text and re.search(r"(?<![0-9])" + str(units) + r"(?![0-9])", text) is not None
            and all(item not in text for item in banned))


def run(directory, base, model, qwen_no_thinking, backend_factory=None):
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / "demo.sqlite"
    if db.exists() or (directory / "verdict.json").exists():
        raise ValueError("Supply a fresh demo directory to keep each run separate")
    first, updated = threading.Event(), threading.Event()
    packets = []
    def observe(job, piece):
        packets.append({"task": job["id"], "version": job["version"], "first_text": piece[:32],
                        "host_monotonic_ns": time.monotonic_ns()})
        if not first.is_set():
            first.set()
            if not updated.wait(20):
                raise TimeoutError("the two-desk synchronization did not complete")

    class DemoReference(Extractive):
        def generate(self, job, current):
            text = super().generate(job, current)
            observe(job, text)
            return text

    if backend_factory:
        engine = backend_factory(observe)
    else:
        engine = LocalChat(base, model, 70, qwen_no_thinking, observe) if model else DemoReference()
    checks = {}
    with service(db, engine) as (sales, buyer):
        job = task(sales)
        qty = update(sales, "qty", "合计 18 件")
        pending = update(buyer, "eta", "暂估 2026-12-03")
        update(buyer, "eta", "采购私有标记 PRIVATE-Q7", scope="me", confirmed=True)
        checks["unconfirmed_does_not_wake"] = not await_state(sales, job, "waiting")["attempts"]
        old = update(buyer, "eta", "已确认 2026-12-04", pending, True)
        if not first.wait(100):
            updated.set()
            raise TimeoutError("no first content packet")
        try:
            exposed = mail(sales, job)
            fresh = update(buyer, "eta", "改期并确认 2026-12-07", old, True)
        finally:
            updated.set()
        joined = await_state(sales, job, "answered")
        first_mail = mail(sales, job)
        checks["inflight_rebased"] = (
            not exposed and [a["state"] for a in joined["attempts"]] == ["obsolete", "published"]
            and [set(a["evidence"]) for a in joined["attempts"]] == [{qty, old}, {qty, fresh}]
            and len(first_mail) == 1 and set(first_mail[0]["evidence"]) == {qty, fresh})
        final = update(buyer, "eta", "最终确认 2026-12-11", fresh, True)
        buyer_job = task(buyer)
        await_state(sales, job, "answered")
        await_state(buyer, buyer_job, "answered")
        sales_mail, buyer_mail = mail(sales, job), mail(buyer, buyer_job)
        checks["correction_links_original"] = (
            len(sales_mail) == 2 and sales_mail[1]["replaces"] == sales_mail[0]["id"]
            and sales_mail[1]["kind"] == "correction" and set(sales_mail[1]["evidence"]) == {qty, final})
        checks["both_desks_received"] = bool(buyer_mail) and {qty, final}.issubset(buyer_mail[-1]["evidence"])
        checks["addressed_outputs_only"] = request(buyer, f"/v1/tasks/{job}")[0] == 404
        waiting = task(sales, "O8")
        qty2 = update(sales, "qty", "共 25 件", case="O8")
        await_state(sales, waiting, "waiting")
    with service(db, engine) as (sales, buyer):
        promise_restored = await_state(sales, waiting, "waiting")
        eta2 = update(buyer, "eta", "已确认 2026-12-15", confirmed=True, case="O8")
        await_state(sales, waiting, "answered")
        later = mail(sales, waiting)
        checks["reopen_delivers_pending_promise"] = (
            not promise_restored["attempts"] and len(later) == 1 and set(later[0]["evidence"]) == {qty2, eta2})
    office_answers = {
        "sales_after_inflight_update": check_answer(sales_mail[0], "2026-12-07", 18, ["2026-12-04", "PRIVATE-Q7"]),
        "sales_correction": check_answer(sales_mail[1], "2026-12-11", 18, ["2026-12-07", "PRIVATE-Q7"]),
        "after_restart": check_answer(later[0], "2026-12-15", 25, ["PRIVATE-Q7"])}
    result = {"engine":engine.name, "model_calls_observed_first_text":len(packets), "checks":checks,
              "office_answer_checks":office_answers, "first_content_packets":packets,
              "sales_messages":sales_mail,"procurement_messages":buyer_mail,"after_reopen":later,
              "inflight_attempts":joined["attempts"],
              "midstream_condition":"First returned content deliberately held at the central receiver until the new event committed."}
    with (directory / "verdict.json").open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True, type=Path)
    p.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    p.add_argument("--model")
    p.add_argument("--qwen-no-thinking", action="store_true")
    a = p.parse_args()
    result = run(a.data, a.base_url, a.model, a.qwen_no_thinking)
    print(json.dumps({k:result[k] for k in ("engine","checks","office_answer_checks")},ensure_ascii=False,indent=2))
    raise SystemExit(0 if all(result["checks"].values()) and all(result["office_answer_checks"].values()) else 1)
