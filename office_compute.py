"""Compute-only fair admission and bounded JSON RPC to one disposable engine process."""

import hashlib
import json
import multiprocessing as mp
import queue
import time
from types import SimpleNamespace

MAX_IPC = 256 << 10


def namespace(run, *, model, tokenizer, template, adapter, backend, fmt):
    keys = (
        model,
        tokenizer,
        template,
        adapter,
        backend,
        fmt,
        run["project"],
        run["owner"],
        str(run["id"]),
        run["_sig"],
        run["version"],
    )
    return hashlib.sha256(json.dumps(keys, separators=(",", ":")).encode()).hexdigest()


class FairQueue:
    def __init__(self, global_cap=32, project_cap=16, person_cap=4):
        if not 1 <= person_cap <= project_cap <= global_cap <= 256:
            raise ValueError("Invalid compute capacity")
        self.bounds = (global_cap, project_cap, person_cap)
        self.waiting = []
        self.active = {}
        self.turn = 0
        self.last = {}
        self.next_lane = "interactive"

    def add(self, job):
        owner = job.run.get("owner", "demo")
        project = job.run.get("project", job.run.get("subject", "demo"))
        if job.run.get("priority", "interactive") not in ("interactive", "background"):
            raise ValueError("Unknown priority")
        pool = list(self.active.values()) + self.waiting
        if (
            len(pool) >= self.bounds[0]
            or sum(p.project == project for p in pool) >= self.bounds[1]
            or sum(p.owner == owner for p in pool) >= self.bounds[2]
        ):
            raise queue.Full("Compute busy; retry or defer")
        job.owner, job.project = owner, project
        self.waiting.append(job)

    def pop(self):
        if not self.waiting:
            return None
        lane = [
            p
            for p in self.waiting
            if p.run.get("priority", "interactive") == self.next_lane
        ] or self.waiting
        job = min(
            lane,
            key=lambda j: (
                self.last.get(("project", j.project), 0),
                self.last.get(("owner", j.owner), 0),
            ),
        )
        self.turn += 1
        self.last["project", job.project] = self.last["owner", job.owner] = self.turn
        self.next_lane = (
            "background"
            if job.run.get("priority", "interactive") == "interactive"
            else "interactive"
        )
        self.waiting.remove(job)
        self.active[job.uid] = job
        return job

    def done(self, uid):
        self.active.pop(uid, None)
        live = {("owner", x.owner) for x in self.waiting + list(self.active.values())}
        live.update(
            ("project", x.project) for x in self.waiting + list(self.active.values())
        )
        self.last = {k: v for k, v in self.last.items() if k in live}


class InputRejected(ValueError):
    """A request was refused before it entered the engine."""


def dump(obj):
    b = json.dumps(
        obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    if len(b) > MAX_IPC:
        raise ValueError("Compute frame exceeds limit")
    return b


def _child(conn, profile, path, options):
    engine = None
    try:
        if profile == "native":
            from office_resident import NativeQwen

            engine = NativeQwen(path, native_snapshots=False, private=True, **options)
        elif profile == "fixture":
            engine = _FixtureEngine(**options)
        else:
            raise ValueError("Unknown worker profile")
        conn.send_bytes(dump([True, "ready"]))
        while True:
            op, args = json.loads(conn.recv_bytes(MAX_IPC))
            if op == "close":
                engine.close()
                engine = None
                conn.send_bytes(dump([True, "closed"]))
                return
            if op == "submit":
                uid, run = args
                try:
                    engine.submit(uid, run)
                except InputRejected:
                    conn.send_bytes(
                        dump(
                            [
                                "refused",
                                "Input exceeded its declared budget or token boundary",
                            ]
                        )
                    )
                    continue
                result = None
            elif op == "abort":
                engine.abort(*args)
                result = None
            elif op == "step":
                result = []
                for o in engine.step():
                    choice = o.outputs[0]
                    result.append(
                        [o.request_id, o.finished, choice.text, choice.finish_reason]
                    )
            else:
                raise ValueError("Unknown engine operation")
            conn.send_bytes(dump([True, result]))
    except (EOFError, BrokenPipeError):
        pass
    except BaseException as e:
        try:
            conn.send_bytes(dump([False, type(e).__name__]))
        except (OSError, ValueError):
            pass
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass
        conn.close()


class ProcessEngine:
    """Only this owner talks to a child. Never transfer SQLite, auth tokens, or callables."""

    def __init__(
        self, profile, path=None, options=None, *, startup=15, step_timeout=10
    ):
        self.timeout = step_timeout
        ctx = mp.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.p = ctx.Process(
            target=_child, args=(child, profile, path, options or {}), daemon=True
        )
        self.p.start()
        child.close()
        self.dead = False
        try:
            self._read(startup)
        except BaseException:
            self.kill()
            raise

    def kill(self):
        if not self.dead:
            self.dead = True
            self.conn.close()
            if self.p.is_alive():
                self.p.terminate()
            self.p.join(0.5)
            if self.p.is_alive():
                self.p.kill()
                self.p.join(2)

    def _read(self, timeout):
        if not self.conn.poll(timeout):
            raise TimeoutError("Engine process timed out")
        ok, val = json.loads(self.conn.recv_bytes(MAX_IPC))
        if ok == "refused":
            raise InputRejected(str(val)[:90])
        if not ok:
            raise RuntimeError("Compute stopped: " + str(val)[:60])
        return val

    def call(self, op, args):
        if self.dead:
            raise RuntimeError("Worker unavailable")
        frame = dump([op, args])
        try:
            self.conn.send_bytes(frame)
            return self._read(self.timeout)
        except InputRejected:
            raise
        except BaseException:
            self.kill()
            raise

    def submit(self, uid, run):
        fields = (
            "id",
            "subject",
            "owner",
            "facts",
            "question",
            "topics",
            "project",
            "version",
            "_sig",
            "output_budget",
        )
        safe = {k: run[k] for k in fields if k in run}
        self.call("submit", [uid, safe])

    def step(self):
        return [
            SimpleNamespace(
                request_id=uid,
                finished=end,
                outputs=[SimpleNamespace(text=text, finish_reason=why)],
            )
            for uid, end, text, why in self.call("step", [])
        ]

    def abort(self, uid):
        self.call("abort", [uid])

    revise = abort

    def close(self):
        try:
            if not self.dead:
                self.call("close", [])
                self.p.join(2)
        finally:
            self.kill()


class _FixtureEngine:
    def __init__(self, *, behavior="ok"):
        self.jobs = {}
        self.behavior = behavior
        if behavior == "startup-stall":
            time.sleep(60)

    def submit(self, uid, run):
        if run.get("output_budget") == 0:
            raise InputRejected("Invalid reserved output")
        self.jobs[uid] = run

    def abort(self, uid):
        self.jobs.pop(uid, None)

    def step(self):
        if self.behavior == "stall":
            time.sleep(60)
        if self.behavior == "oom":
            raise MemoryError()
        out = [
            SimpleNamespace(
                request_id=k,
                finished=True,
                outputs=[SimpleNamespace(text="fixture", finish_reason="stop")],
            )
            for k in self.jobs
        ]
        self.jobs.clear()
        return out

    def close(self):
        pass
