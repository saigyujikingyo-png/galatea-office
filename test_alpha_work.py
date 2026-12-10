import io
import threading
from pathlib import Path

from central import Rejected
from office_tools import LocalFixtureSink
from test_alpha_files import Fixture


class WorkTests(Fixture):
    def watch(self, owner="p0", topics=None, selector="latest", pinned=None, budget=12):
        return self.app.watch(
            owner,
            self.d,
            "report",
            selector,
            pinned,
            topics or [],
            120,
            budget,
            self.nonce(),
        )["task"]

    def test_missing_formal_draft_fact_wakes_only_subscribers(self):
        a = self.app
        task = self.watch(topics=["eta"])
        self.wait(task, "waiting")
        draft = a.draft("p0", self.d, io.BytesIO(b"v1"), None, "manual", "d")["draft"]
        a.review("p0", self.d, draft, "r")
        self.assertEqual(a.report("p0", task)["revision"], 1)
        v = a.publish("p0", self.d, draft, None, "p")["version"]
        a.fact("p0", self.d, "unrelated", "none", 0, "u")
        self.assertEqual(a.report("p0", task)["revision"], 1)
        a.fact("p0", self.d, "eta", "Friday", 0, "f")
        self.wait(task)
        self.assertIn("Friday", a.messages("p0")[0]["text"])
        exact = self.watch(selector="exact", pinned=v)
        self.wait(exact)
        a.fact(
            "p0",
            self.d,
            "eta",
            "Tuesday",
            a.one("SELECT max(id) FROM events WHERE topic='eta'")[0],
            "f2",
        )
        self.wait(task)
        entries = [r for r in a.messages("p0") if r["task"] == task]
        self.assertIsNone(entries[0]["text"])
        self.assertEqual(entries[1]["replaces"], entries[0]["id"])
        self.assertEqual(a.report("p0", exact)["revision"], 1)
        self.publish(b"v2", v)
        self.wait(task)
        self.assertEqual(a.report("p0", exact)["revision"], 1)

    def test_revoke_during_generation_expiry_mail_and_close(self):
        a = self.app
        self.publish()
        self.right("g:team", "read", expires=1100)
        start, go = threading.Event(), threading.Event()

        class Gate:
            name = "barrier"

            def generate(self, run, current):
                start.set()
                go.wait(3)
                return "sensitive result"

        a.engine = Gate()
        t = self.watch("p1")
        self.assertTrue(start.wait(2))
        a.membership("local-operator", "p1", "team", False)
        go.set()
        self.wait(t, "blocked", "p1")
        with a.cv:
            a.cv.wait_for(lambda: not a.native_claims, 2)
        self.assertEqual(a.messages("p1"), [])
        a.membership("local-operator", "p1", "team", True)
        self.wait(t, "answered", "p1")
        self.assertEqual(a.messages("p1")[0]["text"], "sensitive result")
        self.now[0] = 1100
        self.assertIsNone(a.messages("p1")[0]["text"])
        a.cancel("p1", t, "cancel")
        a.membership("local-operator", "p1", "team", True)
        self.assertEqual(a.report("p1", t)["state"], "closed")

    def test_missed_notification_duplicate_restart_and_storm(self):
        a = self.app
        self.publish()
        t = self.watch(budget=2)
        self.wait(t)

        def fault(point):
            if point == "after_commit":
                raise RuntimeError("lost wake")

        a.fault = fault
        head = a.listing("p0", "one")[0]["head"]
        a.fault = lambda p: None
        d = a.draft("p0", self.d, io.BytesIO(b"two"), head, "s", "new")["draft"]
        a.review("p0", self.d, d, "r")
        a.fault = fault
        self.assertRaises(RuntimeError, a.publish, "p0", self.d, d, head, "p")
        a.fault = lambda p: None
        v = a.publish("p0", self.d, d, head, "p")["version"]
        self.wait(t)
        with a.tx():
            for _ in range(20):
                a.reconcile(self.d, a.checkpoint())
        self.assertEqual(a.report("p0", t)["revision"], 2)
        self.publish(b"three", v)
        self.wait(t, "exhausted")
        a.stop()
        self.app = self.make()
        self.assertEqual(self.app.report("p0", t)["state"], "exhausted")
        self.assertEqual(
            self.app.one("SELECT count(*) FROM mail WHERE task=?", (t,))[0], 2
        )


class ToolTests(Fixture):
    def test_workspace_scoped_and_unpublished(self):
        a = self.app
        item = a.workspace_put("p1", "Private draft", b"test", 10, "n")["item"]
        self.assertEqual(a.workspace("p0"), [])
        self.assertRaises(Rejected, a.workspace_get, "p0", item)
        self.assertEqual(a.one("SELECT count(*) FROM versions")[0], 0)
        root = Path(self.tmp.name) / "import"
        root.mkdir(mode=0o700)
        (root / "file").write_bytes(b"manual")
        (root / "alias").symlink_to(root / "file")
        self.assertRaises(Rejected, a.import_fixture, "p1", root, "../file", "bad")
        self.assertRaises(OSError, a.import_fixture, "p1", root, "alias", "symlink")
        a.import_fixture("p1", root, "file", "ok")
        self.assertTrue((root / "file").is_file())
        self.now[0] += 10
        self.assertRaises(Rejected, a.workspace_get, "p1", item)
        self.assertEqual(a.clean_workspace(), 1)

    def test_bounded_tools_connector_stale_cursor(self):
        a = self.app
        self.publish()
        t = a.watch("p0", self.d, "wait", "latest", None, ["missing"], 120, 2, "watch")[
            "task"
        ]
        calls = [
            dict(tool="sum", args={"values": ["0.1", "0.2"]}),
            dict(tool="read", args={"doc": self.d}),
        ]
        result = a.tool_batch("p0", t, "read", 1100, calls)
        self.assertEqual([r["value"] for r in result], ["0.3", "12"])
        self.assertEqual(a.one("select count(*) from attempts")[0], 0)
        self.assertRaises(Rejected, a.tool_batch, "p1", t, "read", 1100, calls)
        self.assertRaises(Rejected, a.tool_batch, "p0", t, "read", 1100, calls * 5)
        a.fixture_source("erp", "one", 1, "fact")
        self.assertEqual(a.sync("p1", "erp", 0)["cursor"], 1)
        self.assertRaises(Rejected, a.sync, "p1", "erp", 0)
        self.assertRaises(Rejected, a.sync, "p9", "erp", 0)
        a.fixture_source("erp", "one", 1, "fact", False)
        self.assertRaises(Rejected, a.sync, "p1", "erp", 1)

    def test_effect_fence_crash_reconcile_idempotency(self):
        a = self.app
        v = self.publish()
        sink = LocalFixtureSink(Path(self.tmp.name) / "sink")

        def make(dest, nonce):
            p = a.propose(
                "p0", self.d, v, dest, "payables test", "amount 12", 1100, nonce
            )
            return p["proposal"], p["digest"]

        high, hd = make("fixture:restricted", "h")
        self.assertRaises(Rejected, a.approve, "p0", high, hd, "fail")
        i, d = make("fixture:inbox", "new")
        self.assertEqual(a.preview("p0", i)["body"], "amount 12")
        self.assertRaises(Rejected, a.approve, "p0", i, "different", "bad")
        self.assertRaises(Rejected, a.deliver, "p0", i, d, sink)
        a.approve("p0", i, d, "yes")

        def crash(point):
            if point == "effect_before_ack":
                raise RuntimeError()

        a.fault = crash
        self.assertRaises(Rejected, a.deliver, "p0", i, d, sink)
        self.assertEqual(a.preview("p0", i)["state"], "unknown")
        self.assertRaises(Rejected, a.deliver, "p0", i, d, sink)
        self.assertEqual(len(list(sink.root.iterdir())), 1)
        self.assertEqual(a.reconcile_effect("p0", i, sink), a.deliver("p0", i, d, sink))
        j, d2 = make("fixture:inbox", "new2")
        a.approve("p0", j, d2, "yes2")
        self.right("p:p0", "download", active=False)
        self.assertRaises(Rejected, a.deliver, "p0", j, d2, sink)
        self.assertEqual(len(list(sink.root.iterdir())), 1)
