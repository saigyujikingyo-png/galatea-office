"""Local acceptance suite. Uses loopback, temporary synthetic data and no model weights."""
import concurrent.futures
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from central import Central
from inference import Extractive, LocalChat
from office import desks, request


def uid():
    return uuid.uuid4().hex


def say(topic, text, expected=0, scope="team", case="O7", nonce=None):
    return dict(op="say", id=nonce or uid(), case=case, topic=topic,
                text=text, expected=expected, scope=scope)


def ask(topics=("eta",), wait=False, case="O7", nonce=None):
    return dict(op="ask", id=nonce or uid(), case=case, topics=list(topics),
                text="请按最新来源报告交期及已知情况", wait=wait)


def write(port, data):
    code, result = request(port, "/v1/command", data)
    if code != 200:
        raise AssertionError((code, result))
    return result


def eventually(read, accept, timeout=6):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        last = read()
        if accept(last):
            return last
        time.sleep(0.015)
    raise AssertionError(f"Timed out; last observable state: {last}")


def state(port, task, expected):
    return eventually(lambda: request(port, f"/v1/tasks/{task}")[1], lambda t: t["state"] == expected)


def inbox(port):
    return request(port, "/v1/inbox")[1]


@contextmanager
def running(path, engine=None):
    central = Central(path, engine or Extractive())
    try:
        with desks(central, 0, 0) as p:
            yield p["sales"], p["procurement"]
    finally:
        central.stop()


class LateAnswer(Extractive):
    """Ignores logical cancellation and returns the old result after the update."""
    def __init__(self):
        self.started = threading.Event()
        self.resume = threading.Event()

    def generate(self, run, current):
        old = super().generate(run, current)
        if not self.started.is_set():
            self.started.set()
            if not self.resume.wait(5):
                raise TimeoutError("controlled release did not arrive")
        return old


@contextmanager
def scripted_model(mode):
    """Actual localhost SSE server with controllable packets and original prompt capture."""
    started, release = threading.Event(), threading.Event()
    prompts = []

    class Stream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def emit(self, data):
            self.wfile.write(("data: " + data + "\n\n").encode())
            self.wfile.flush()

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            obj = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            view = json.loads(obj["messages"][-1]["content"])
            prompts.append((obj["model"], obj["stream"], view))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            text = "|".join(f["text"] for f in view["team_facts"] + view["private_facts"]) or "unknown"
            try:
                self.emit(json.dumps({"choices": [{"index": 0, "delta": {"content": text}}]}))
                if mode == "hold" and len(prompts) == 1:
                    started.set()
                    release.wait(10)
                if mode != "eof":
                    reason = "length" if mode == "length" else "stop"
                    self.emit(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}))
                    self.emit("[DONE]")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stream)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.04}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", started, release, prompts
    finally:
        release.set()
        server.shutdown()
        thread.join()
        server.server_close()


@contextmanager
def process_service(directory, extra=()):
    program = Path(__file__).with_name("office.py")
    cmd = [sys.executable, "-B", "-X", "utf8", str(program), "serve", "--data", str(directory),
           "--sales-port", "0", "--procurement-port", "0", *extra]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    first = queue.Queue()
    reader = threading.Thread(target=lambda: first.put(proc.stdout.readline()), daemon=True)
    reader.start()
    try:
        line = first.get(timeout=12)
        if not line.startswith('{"ready"'):
            raise AssertionError(f"Could not start {proc.pid}: {line}")
        yield json.loads(line)["ready"]
    finally:
        if proc.poll() is None:
            proc.terminate()  # The handle is the exact child this fixture created.
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        reader.join(timeout=2)
        proc.stdout.close()


class OfficeTests(unittest.TestCase):
    def setUp(self):
        root = os.environ.get("OFFICE_TEST_ROOT")
        self.directory = Path(tempfile.mkdtemp(prefix="office-verification-", dir=root))
        self.db = self.directory / "office.sqlite"

    def test_two_concurrent_inferences_share_two_employee_sources(self):
        both = threading.Barrier(2)

        class Concurrent(Extractive):
            def generate(self, run, current):
                both.wait(timeout=4)
                return super().generate(run, current)

        with running(self.db, Concurrent()) as (sales, buyer):
            eta = write(buyer, say("eta", "周一到货"))["event"]
            count = write(sales, say("qty", "18件"))["event"]
            jobs = [write(port, ask(("eta", "qty")))["task"] for port in (sales, buyer)]
            for port, job in zip((sales, buyer), jobs):
                state(port, job, "answered")
                item = inbox(port)[0]
                self.assertEqual(set(item["evidence"]), {eta, count})
                self.assertIn("周一到货", item["text"])
                self.assertIn("18件", item["text"])
            self.assertEqual(request(buyer, f"/v1/tasks/{jobs[0]}")[0], 404)

    def test_update_while_late_uncancellable_result_returns(self):
        engine = LateAnswer()
        with running(self.db, engine) as (sales, buyer):
            old = write(buyer, say("eta", "周五"))["event"]
            job = write(sales, ask())["task"]
            self.assertTrue(engine.started.wait(4))
            new = write(buyer, say("eta", "周一", old))["event"]
            engine.resume.set()
            result = state(sales, job, "answered")
            self.assertEqual([(a["state"], a["evidence"]) for a in result["attempts"]],
                             [("obsolete", [old]), ("published", [new])])
            self.assertEqual([m["evidence"] for m in inbox(sales)], [[new]])
            self.assertNotIn("周五", inbox(sales)[0]["text"])

    def test_actual_sse_stream_is_rebuilt_from_new_input(self):
        with scripted_model("hold") as (url, started, release, prompts):
            with running(self.db, LocalChat(url, "synthetic-test", 4)) as (sales, buyer):
                old = write(buyer, say("eta", "old-eta"))["event"]
                write(sales, say("qty", "18"))
                write(buyer, say("qty", "private-buyer-only", scope="me"))
                job = write(sales, ask(("eta", "qty")))["task"]
                self.assertTrue(started.wait(4))
                new = write(buyer, say("eta", "new-eta", old))["event"]
                self.assertEqual(inbox(sales), [])
                release.set()
                result = state(sales, job, "answered")
                self.assertEqual([a["state"] for a in result["attempts"]], ["obsolete", "published"])
                self.assertEqual(len(prompts), 2)
                self.assertTrue(all(n == "synthetic-test" and st for n, st, _ in prompts))
                self.assertEqual([p[2]["team_facts"][0]["id"] for p in prompts], [old, new])
                self.assertEqual([p[2]["private_facts"] for p in prompts], [[], []])
                self.assertEqual([m["text"] for m in inbox(sales)], ["new-eta|18"])

    def test_after_delivery_append_correction_and_stop_on_close(self):
        with running(self.db) as (sales, buyer):
            old = write(buyer, say("eta", "周五"))["event"]
            question = ask()
            job = write(sales, question)["task"]
            first = state(sales, job, "answered")
            self.assertEqual(len(first["attempts"]), 1)
            original = inbox(sales)[0]
            update = say("eta", "周一", old)
            new = write(buyer, update)["event"]
            self.assertEqual(write(buyer, update)["event"], new)
            self.assertEqual(write(sales, question)["task"], job)
            state(sales, job, "answered")
            mails = inbox(sales)
            self.assertEqual(mails[0], original)
            self.assertEqual((mails[1]["kind"], mails[1]["replaces"], mails[1]["evidence"]),
                             ("correction", original["id"], [new]))
            self.assertEqual(request(sales, f"/v1/inbox?after={original['id']}")[1], [mails[1]])
            self.assertEqual(inbox(buyer), [])
            self.assertEqual(request(buyer, "/v1/command", dict(op="close", id=uid(), task=job))[0], 404)
            write(sales, dict(op="close", id=uid(), task=job))
            write(buyer, say("eta", "周三", new))
            self.assertEqual(request(sales, f"/v1/tasks/{job}")[1]["state"], "closed")
            self.assertEqual(inbox(sales), mails)

    def test_source_and_explicit_confirmation_wake_then_retract(self):
        with running(self.db) as (sales, buyer):
            gate = dict(ask(wait=True), confirmation={"topic": "eta", "author": "procurement"})
            job = write(sales, gate)["task"]
            state(sales, job, "waiting")
            wrong = write(sales, dict(say("eta", "sales believes Friday"), confirmed=True))["event"]
            state(sales, job, "waiting")
            tentative = write(buyer, say("eta", "maybe Monday", wrong))["event"]
            write(buyer, dict(say("eta", "private note", scope="me"), confirmed=True))
            state(sales, job, "waiting")
            self.assertEqual(inbox(sales), [])
            firm = write(buyer, dict(say("eta", "Monday", tentative), confirmed=True))["event"]
            state(sales, job, "answered")
            revoked = write(buyer, say("eta", "date under review", firm))["event"]
            state(sales, job, "waiting")
            self.assertEqual([m["kind"] for m in inbox(sales)], ["answer", "pending"])
            final = write(buyer, dict(say("eta", "Wednesday", revoked), confirmed=True))["event"]
            state(sales, job, "answered")
            receipts = inbox(sales)
            self.assertEqual([m["evidence"] for m in receipts], [[firm], [revoked], [final]])
            self.assertEqual([m["replaces"] for m in receipts], [None, receipts[0]["id"], receipts[1]["id"]])

    def test_two_updates_coalesce_before_late_result_and_close_in_flight(self):
        gate = LateAnswer()
        with running(self.db, gate) as (sales, buyer):
            old = write(buyer, say("eta", "original"))["event"]
            job = write(sales, ask())["task"]
            self.assertTrue(gate.started.wait(4))
            mid = write(buyer, say("eta", "tentative", old))["event"]
            final = write(buyer, say("eta", "settled", mid))["event"]
            gate.resume.set()
            task = state(sales, job, "answered")
            self.assertEqual([a["evidence"] for a in task["attempts"]], [[old], [final]])
            self.assertEqual(len(inbox(sales)), 1)
        gate = LateAnswer()
        with running(self.directory / "closed.sqlite", gate) as (sales, _):
            job = write(sales, ask())["task"]
            self.assertTrue(gate.started.wait(4))
            write(sales, dict(op="close", id=uid(), task=job))
            gate.resume.set()
            eventually(lambda: request(sales, f"/v1/tasks/{job}")[1]["attempts"],
                       lambda attempts: attempts and attempts[-1]["state"] == "closed")
            self.assertEqual(inbox(sales), [])

    def test_unrelated_subject_topic_and_private_update_do_not_invalidate(self):
        gate = LateAnswer()
        with running(self.db, gate) as (sales, buyer):
            old = write(buyer, say("eta", "Monday"))["event"]
            mine = write(sales, say("note", "sales-private", scope="me"))["event"]
            job = write(sales, ask(("eta", "note")))["task"]
            self.assertTrue(gate.started.wait(4))
            write(buyer, say("eta", "foreign-private", scope="me"))
            write(buyer, say("eta", "different-order", case="O8"))
            write(buyer, say("price", "different-topic"))
            gate.resume.set()
            result = state(sales, job, "answered")
            self.assertEqual([(a["version"], a["evidence"]) for a in result["attempts"]], [(1, [old, mine])])
            self.assertNotIn("sales-private", str(request(buyer, "/v1/facts?case=O7")[1]))
            self.assertNotIn("foreign-private", str(inbox(sales)))

    def test_concurrent_writers_compare_source_version_and_idempotency_keys(self):
        with running(self.db) as (sales, buyer):
            sync = threading.Barrier(2)
            def writer(port, value):
                sync.wait(timeout=4)
                return request(port, "/v1/command", say("eta", value))
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(writer, sales, "Friday"), pool.submit(writer, buyer, "Monday")]
                codes = sorted(f.result(timeout=5)[0] for f in futures)
            self.assertEqual(codes, [200, 409])
            self.assertEqual(len(request(sales, "/v1/facts?case=O7")[1]), 1)
            first = say("qty", "18", nonce="command01")
            self.assertEqual(write(buyer, first), write(buyer, first))
            self.assertEqual(request(buyer, "/v1/command", dict(first, text="19"))[0], 409)

    def test_wait_offline_and_resume_after_real_process_exit(self):
        with process_service(self.directory) as p:
            ticket = ask(("eta", "qty"), wait=True)
            job = write(p["sales"], ticket)["task"]
            write(p["sales"], say("qty", "18"))
            result = state(p["sales"], job, "waiting")
            self.assertEqual(result["attempts"], [])
        with process_service(self.directory) as p:
            self.assertEqual(request(p["sales"], f"/v1/tasks/{job}")[1]["state"], "waiting")
            write(p["procurement"], say("eta", "Monday"))
            state(p["sales"], job, "answered")
            self.assertEqual(len(inbox(p["sales"])), 1)
            self.assertEqual(write(p["sales"], ticket)["task"], job)
            self.assertIn("Monday", inbox(p["sales"])[0]["text"])

    def test_abrupt_process_exit_with_unpublished_draft(self):
        with scripted_model("hold") as (url, started, release, _):
            config = ("--model", "stub", "--base-url", url)
            with process_service(self.directory, config) as p:
                write(p["procurement"], say("eta", "Monday"))
                job = write(p["sales"], ask())["task"]
                self.assertTrue(started.wait(4))
                self.assertEqual(inbox(p["sales"]), [])
            release.set()
            with process_service(self.directory, config) as p:
                result = state(p["sales"], job, "answered")
                self.assertEqual([a["state"] for a in result["attempts"]], ["abandoned_restart", "published"])
                self.assertEqual(len(inbox(p["sales"])), 1)

    def test_incomplete_and_truncated_model_stream_do_not_publish(self):
        for mode in ("eof", "length"):
            with self.subTest(mode=mode), scripted_model(mode) as (url, _, __, ___):
                with running(self.directory / (mode + ".sqlite"), LocalChat(url, "stub")) as (sales, _):
                    job = write(sales, ask())["task"]
                    result = state(sales, job, "failed")
                    self.assertEqual(result["attempts"][-1]["state"], "failed")
                    self.assertEqual(inbox(sales), [])

    def test_only_one_live_central_owner_per_database(self):
        import sqlite3
        with running(self.db):
            with self.assertRaises(sqlite3.OperationalError):
                Central(self.db, Extractive())

    def test_reopening_rejects_changed_engine_id(self):
        with running(self.db):
            pass
        with self.assertRaisesRegex(ValueError, "different backend"):
            Central(self.db, LocalChat("http://127.0.0.1:8123/v1", "other"))

    def test_employee_cli_uses_registered_desk_and_confirmation(self):
        def cli(port, *args):
            call = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).with_name("office.py")),
                                   "--port", str(port), *args], check=True, capture_output=True, timeout=6,
                                  encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return json.loads(call.stdout)
        with running(self.db) as (sales, buyer):
            response = cli(sales, "ask", "O7", "等采购确认交期再通知", "--topics", "eta",
                           "--require-confirmation", "eta=procurement", "--id", "sales001")
            job = response["result"]["task"]
            state(sales, job, "waiting")
            ev = cli(buyer, "say", "O7", "2026-12-07", "--topic", "eta", "--expected", "0",
                     "--confirm", "--id", "buyer001")["result"]["event"]
            state(sales, job, "answered")
            self.assertEqual(cli(sales, "inbox")[0]["evidence"], [ev])


if __name__ == "__main__":
    unittest.main(verbosity=2)
