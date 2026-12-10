import base64
import hashlib
import hmac
import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from office_authority import Offline
from office_security import Gateway
from office_web import Server
from test_alpha_files import Fixture


class WebTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = Server(0, self.app)
        th = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.025},
            daemon=True,
        )
        th.start()

        def close():
            self.server.shutdown()
            th.join(2)
            self.server.server_close()

        self.addCleanup(close)

    def http(self, person, op, p=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        h = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.tokens[person],
            **(headers or {}),
        }
        try:
            c.request("POST", "/api/" + op, json.dumps({} if p is None else p), h)
            r = c.getresponse()
            data = r.read()
            return r.status, (
                data
                if r.getheader("Content-Type") == "application/octet-stream"
                else json.loads(data)
            )
        finally:
            c.close()

    def test_ten_sessions_spoof_host_and_origin(self):
        for p in self.people:
            self.assertEqual(self.http(p, "me")[1]["principal"], p)
        for kw in (
            {"Host": "elsewhere.invalid"},
            {"Origin": "https://untrusted.invalid"},
            {"X-Actor": "p0"},
        ):
            self.assertEqual(self.http("p2", "me", headers=kw)[0], 403)
        self.assertEqual(self.http("p1", "me", {"actor": "p0"})[0], 400)
        self.assertEqual(
            self.http("p1", "me", headers={"Authorization": "Bearer invalid"})[0], 401
        )
        self.assertEqual(
            self.http("p1", "me", headers={"Content-Type": "text/plain"})[0], 415
        )
        self.now[0] += 28800
        self.assertEqual(self.http("p1", "me")[0], 401)

    def test_model_off_formal_publication_search_permissions_old_links(self):
        a = self.app
        a.engine = Offline()
        d = self.d
        new = self.http(
            "p0",
            "draft",
            dict(
                doc=d,
                body=base64.b64encode(b"synthetic-S42").decode(),
                parent=None,
                source="test",
                nonce="a",
            ),
        )[1]["draft"]
        self.assertEqual(self.http("p0", "read", {"doc": d})[0], 404)
        self.assertEqual(
            self.http("p0", "publish", dict(doc=d, v=new, expected=None, nonce="p"))[0],
            409,
        )
        self.http("p0", "review", dict(doc=d, draft=new, nonce="r"))
        v = self.http("p0", "publish", dict(doc=d, v=new, expected=None, nonce="p"))[1][
            "version"
        ]
        self.assertEqual(
            self.http("p1", "search", {"project": "one", "query": "S42"}), (200, [])
        )
        for op in ("read", "download", "history"):
            self.assertEqual(self.http("p1", op, {"doc": d})[0], 404)
        self.right("p:p1", "discover", "read", "download")
        self.assertEqual(
            self.http("p1", "search", {"project": "one", "query": "S42"})[1][0]["id"], d
        )
        self.assertEqual(
            self.http("p1", "download", {"doc": d, "v": v})[1], b"synthetic-S42"
        )
        self.assertEqual(self.http("p1", "history", {"doc": d})[0], 404)
        self.right("p:p1", "download", active=False)
        self.assertEqual(self.http("p1", "download", {"doc": d, "v": v})[0], 404)
        t = self.http(
            "p1",
            "watch",
            dict(
                doc=d,
                question="summarize",
                selector="latest",
                pinned=None,
                topics=[],
                ttl=100,
                budget=2,
                nonce="watch",
            ),
        )[1]["task"]
        self.wait(t, "blocked", "p1")
        self.assertEqual(
            self.http("p1", "task", {"task": t})[1]["reason"], "model disabled"
        )

    def test_read_correction_and_concurrent_publish(self):
        d = self.d
        v = self.publish()
        t = self.app.watch("p0", d, "summary", "latest", None, [], 60, 8, "w")["task"]
        self.wait(t)
        vs = []
        for s in ("new-a", "new-b"):
            dr = self.http(
                "p0",
                "draft",
                dict(
                    doc=d,
                    parent=v,
                    source="one",
                    body=base64.b64encode(s.encode()).decode(),
                    nonce=s,
                ),
            )[1]["draft"]
            vs.append(dr)
            self.http("p0", "review", dict(doc=d, draft=dr, nonce="r" + s))
        with ThreadPoolExecutor(2) as pool:
            rs = list(
                pool.map(
                    lambda x: self.http(
                        "p0", "publish", dict(doc=d, v=x, expected=v, nonce=x)
                    )[0],
                    vs,
                )
            )
        self.assertEqual(sorted(rs), [200, 409])
        self.wait(t)
        rows = self.http("p0", "inbox")[1]
        self.assertEqual([x["kind"] for x in rows], ["withdrawn", "correction"])
        self.assertEqual(rows[1]["replaces"], rows[0]["id"])
        self.assertEqual(self.http("p1", "inbox")[1], [])

    def test_gateway_signature_and_expiry(self):
        key = b"synthetic-key-for-unit-tests-only-000"
        self.server.gateway = Gateway(key)

        def token(p):
            b = base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=")
            return b + "." + hmac.new(key, b.encode(), hashlib.sha256).hexdigest()

        claims = dict(
            iss="office-gateway",
            aud="galatea-office-alpha",
            sub="p1",
            nbf=990,
            exp=1100,
            sid="session",
        )
        for v, expected in [
            (token(claims), 200),
            (token(dict(claims, aud="other")), 401),
            (token(dict(claims, exp=2000)), 401),
            (token(claims) + "1", 401),
        ]:
            self.assertEqual(
                self.http("p1", "me", headers={"Authorization": "Bearer " + v})[0],
                expected,
            )
        self.now[0] = 1100
        self.assertEqual(
            self.http("p1", "me", headers={"Authorization": "Bearer " + token(claims)})[
                0
            ],
            401,
        )
