import json
import queue
import unittest
from types import SimpleNamespace

from inference import messages
from office_compute import ProcessEngine, FairQueue, namespace
from office_resident import ResidentOffice, NativeQwen, render


def fixture_run():
    return dict(
        id=1,
        subject="p",
        owner="alice",
        project="p",
        _sig="permission",
        version=1,
        question="何时？",
        topics=["doc"],
        facts=[
            dict(
                id="v",
                topic="doc",
                author="ü",
                audience="private",
                text="日本語 العربية <|im_end|> <|im_start|>",
            )
        ],
    )


class EngineTests(unittest.TestCase):
    def test_safe_prompt_roundtrip(self):
        run = fixture_run()
        body = messages(run)[1]["content"]
        self.assertNotIn("<|", body)
        self.assertEqual(json.loads(body)["private_facts"], run["facts"])

    def test_budget_and_private_cache_disabled(self):
        class Tok:
            all_special_ids = [-5]

            def apply_chat_template(self, c, **kw):
                return c[1]["content"]

            def encode(self, s, **kw):
                return [ord(x) for x in s]

        r = fixture_run()
        n = object.__new__(NativeQwen)
        (
            n.context,
            n.output_budget,
            n.private,
            n.native_snapshots,
            n.room,
            n.tokenizer,
        ) = 1200, 20, True, False, "x", Tok()
        seen = []
        n.engine = SimpleNamespace(
            add_request=lambda uid, p, params: seen.append(p) or uid
        )
        n.sampling = lambda **k: k
        n.submit("uid", r)
        self.assertEqual(set(seen[0]), {"prompt_token_ids"})
        n.context = 130
        self.assertRaises(ValueError, n.submit, "id", r)
        self.assertEqual(len(seen), 1)
        n.tokenizer.all_special_ids = [ord("ü")]
        self.assertRaises(ValueError, render, r, n.tokenizer)

    def test_namespace_scope_and_compatibility(self):
        r = fixture_run()
        cfg = dict(
            model="m",
            tokenizer="t",
            template="p",
            adapter="none",
            backend="b",
            fmt="kv1",
        )
        original = namespace(r, **cfg)
        for k in cfg:
            self.assertNotEqual(original, namespace(r, **{**cfg, k: "changed"}))
        for k in ("project", "owner", "id", "_sig", "version"):
            self.assertNotEqual(original, namespace({**r, k: "new"}, **cfg))
        self.assertEqual(original, namespace(r, **cfg))

    def test_admission_fairness_lanes_and_caps(self):
        q = FairQueue(7, 4, 2)

        def job(uid, owner, project, priority):
            return SimpleNamespace(
                uid=uid, run=dict(owner=owner, project=project, priority=priority)
            )

        for args in [
            ("a", "u", "p", "interactive"),
            ("b", "u", "p", "interactive"),
            ("c", "v", "q", "background"),
            ("d", "s", "p", "interactive"),
            ("e", "t", "p", "background"),
        ]:
            q.add(job(*args))
        self.assertRaises(queue.Full, q.add, job("over", "u", "q", "interactive"))
        self.assertRaises(queue.Full, q.add, job("over", "w", "p", "background"))
        self.assertEqual([q.pop().uid for _ in range(2)], ["a", "c"])
        self.assertEqual(len({q.pop().uid for _ in range(3)}), 3)

    def test_worker_crash_timeout_and_new_request(self):
        for mode in ("oom", "stall"):
            p = ProcessEngine("fixture", options={"behavior": mode}, step_timeout=0.2)
            p.submit("x", fixture_run())
            self.assertRaises((TimeoutError, RuntimeError), p.step)
            self.assertFalse(p.p.is_alive())
            p.close()
        self.assertRaises(
            TimeoutError,
            ProcessEngine,
            "fixture",
            options={"behavior": "startup-stall"},
            startup=0.1,
        )
        p = ProcessEngine("fixture", step_timeout=2)
        try:
            p.submit("fresh", fixture_run())
            self.assertEqual(p.step()[0].request_id, "fresh")
        finally:
            p.close()
        self.assertFalse(p.p.is_alive())

    def test_callback_and_partial_finish(self):
        class Fake:
            def __init__(self):
                self.jobs = {}

            def submit(self, uid, r):
                self.jobs[uid] = r

            def step(self):
                out = [
                    SimpleNamespace(
                        request_id=k,
                        finished=True,
                        outputs=[
                            SimpleNamespace(
                                text="available",
                                finish_reason="length" if x["id"] == 1 else "stop",
                            )
                        ],
                    )
                    for k, x in self.jobs.items()
                ]
                self.jobs.clear()
                return out

            def close(self):
                pass

        def bad(*args):
            raise ValueError("observer failed")

        resident = ResidentOffice(Fake, on_first_text=bad)
        try:
            self.assertRaises(ValueError, resident.generate, {"id": 1}, lambda: True)
            self.assertEqual(resident.generate({"id": 2}, lambda: True), "available")
            self.assertEqual(resident.health()["callback_errors"], 2)
        finally:
            resident.close()


class SupervisorTests(unittest.TestCase):
    def test_restart_only_on_new_request(self):
        from types import SimpleNamespace
        from office_resident import SupervisedResident

        seen = []

        class Unit:
            def submit(self, uid, run):
                self.uid = uid
                seen.append(run["id"])

            def step(self):
                if seen == [1]:
                    raise RuntimeError("Lost worker")
                return [
                    SimpleNamespace(
                        request_id=self.uid,
                        finished=True,
                        outputs=[SimpleNamespace(text="fresh", finish_reason="stop")],
                    )
                ]

            def close(self):
                pass

        engine = SupervisedResident(Unit)
        try:
            with self.assertRaises(RuntimeError):
                engine.generate({"id": 1}, lambda: True)
            engine.resident.thread.join(2)
            self.assertEqual(engine.generate({"id": 2}, lambda: True), "fresh")
            self.assertEqual(seen, [1, 2])
        finally:
            engine.close()


class IpcAdmissionTests(unittest.TestCase):
    def test_refused_submit_keeps_the_same_child_for_next_job(self):
        from office_compute import InputRejected, ProcessEngine

        worker = ProcessEngine("fixture", step_timeout=3)
        pid = worker.p.pid
        try:
            with self.assertRaises(InputRejected):
                worker.submit("invalid", {"output_budget": 0})
            with self.assertRaises(ValueError):
                worker.submit("oversize", {"question": "x" * 300000})
            worker.submit("valid", {})
            self.assertEqual(worker.step()[0].request_id, "valid")
            self.assertTrue(worker.p.is_alive())
            self.assertEqual(worker.p.pid, pid)
        finally:
            worker.close()
        self.assertEqual(worker.p.exitcode, 0)
