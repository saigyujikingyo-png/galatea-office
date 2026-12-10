import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from central import Rejected
from office_tools import LocalFixtureSink
from office_web import Server
from test_alpha_files import Fixture


class BoundaryTests(Fixture):
    def test_latest_changed_between_metadata_and_read(self):
        v = self.publish(b"old")
        read = self.app.store.read
        once = [False]

        def overlap(blob):
            out = read(blob)
            if not once[0]:
                once[0] = True
                self.publish(b"new", v)
            return out

        with patch.object(self.app.store, "read", overlap):
            with self.assertRaises(Rejected) as e:
                self.app.read("p0", self.d)
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(self.app.read("p0", self.d, v), b"old")

    def test_workspace_derived_loses_right_and_old_generation(self):
        a = self.app
        v = self.publish()
        self.right("p:p1", "read")
        t = a.watch("p1", self.d, "report", "latest", None, [], 120, 12, "watch")[
            "task"
        ]
        self.wait(t, owner="p1")
        i = a.workspace_put("p1", "Derived", b"old", 120, "one", t)["item"]
        own = a.workspace_put("p1", "Unpublished", b"private", 120, "two")["item"]
        self.right("p:p1", "read", active=False)
        self.assertRaises(Rejected, a.workspace_get, "p1", i)
        self.assertEqual([x["id"] for x in a.workspace("p1")], [own])
        self.right("p:p1", "read")
        self.publish(b"new", v)
        self.assertRaises(Rejected, a.workspace_get, "p1", i)
        self.assertEqual(a.workspace_get("p1", own), b"private")

    def test_inventory_does_not_import_and_change_requires_new_inventory(self):
        a = self.app
        root = Path(self.tmp.name) / "imports"
        root.mkdir(mode=0o700)
        p = root / "plan"
        p.write_bytes(b"one")
        m = a.inventory(root, "plan")
        self.assertEqual(a.workspace("p0"), [])
        p.write_bytes(b"two")
        self.assertRaises(Rejected, a.import_fixture, "p0", root, "plan", "x", m)
        i = a.import_fixture("p0", root, "plan", "x", a.inventory(root, "plan"))["item"]
        self.assertEqual(a.workspace_get("p0", i), b"two")
        self.assertIsNone(a.listing("p0", "one")[0]["head"])

    def test_approved_payload_and_terminal_receipt(self):
        a = self.app
        v = self.publish()
        sink = LocalFixtureSink(Path(self.tmp.name) / "sink")

        def make(n):
            p = a.propose("p0", self.d, v, "fixture:inbox", "demo", "value", 1100, n)
            a.approve("p0", p["proposal"], p["digest"], n + "approve")
            return p["proposal"], p["digest"]

        i, d = make("one")
        with a.tx():
            a.db.execute("UPDATE proposals SET payload=? WHERE id=?", (b"changed", i))
        self.assertRaises(Rejected, a.deliver, "p0", i, d, sink)
        self.assertEqual(list(sink.root.iterdir()), [])
        j, d = make("two")
        put = sink.submit

        def accepted_then_revoked(*args):
            receipt = put(*args)
            self.right("p:p0", "download", active=False)
            return receipt

        with patch.object(sink, "submit", accepted_then_revoked):
            self.assertRaises(Rejected, a.deliver, "p0", j, d, sink)
        state, receipt = a.one("SELECT state,terminal FROM proposals WHERE id=?", (j,))
        self.assertEqual((state, receipt), ("delivered", sink.lookup(j)))

    def test_revoke_between_http_download_chunks(self):
        a = self.app
        self.publish(b"A" * 16384 + b"B" * 16384)
        self.right("p:p1", "download")
        server = Server(0, a)
        th = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        th.start()
        reached, go = threading.Event(), threading.Event()

        def boundary(pos):
            if pos == 16384:
                reached.set()
                go.wait(3)

        server.before_chunk = boundary

        def receive():
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                c.request(
                    "POST",
                    "/api/download",
                    json.dumps({"doc": self.d}),
                    {
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + self.tokens["p1"],
                    },
                )
                r = c.getresponse()
                try:
                    return r.read()
                except http.client.IncompleteRead as e:
                    return e.partial
            finally:
                c.close()

        try:
            with ThreadPoolExecutor(1) as pool:
                f = pool.submit(receive)
                try:
                    self.assertTrue(reached.wait(2))
                    self.right("p:p1", "download", active=False)
                finally:
                    go.set()
                self.assertEqual(f.result(), b"A" * 16384)
        finally:
            go.set()
            server.shutdown()
            th.join(2)
            server.server_close()

    def test_offline_token_rotation(self):
        new = self.app.rotate_token("p0")
        self.assertRaises(Rejected, self.app.identity, self.tokens["p0"])
        self.assertEqual(self.app.identity(new), "p0")

    def test_workspace_to_draft_fences_target_and_staging(self):
        a = self.app
        v = self.publish()
        other = a.create("p0", "one", "Other", "other")["doc"]
        t = a.watch("p0", self.d, "report", "latest", None, [], 120, 12, "watch")[
            "task"
        ]
        self.wait(t)
        i = a.workspace_put("p0", "Derived", b"scratch", 120, "one", t)["item"]
        self.assertRaises(Rejected, a.workspace_draft, "p0", i, other, None, "cross")
        install = a.store.install

        def staged(stream):
            result = install(stream)
            a.workspace_clear("p0", i, "clear")
            return result

        with patch.object(a.store, "install", staged):
            self.assertRaises(Rejected, a.workspace_draft, "p0", i, self.d, v, "same")
        self.assertEqual(
            a.one("SELECT count(*) FROM versions WHERE source=?", ("workspace:" + i,))[
                0
            ],
            0,
        )
