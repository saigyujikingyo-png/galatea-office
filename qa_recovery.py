"""Small measured restore, observing stored bytes and a real previous grant."""

import argparse
import io
import json
import tempfile
import time
from pathlib import Path
from central import Rejected
from office_authority import Office
from office_storage import backup, restore, release_restore


def run(root):
    a = Office(root / "live", workers=0)
    r = {}
    try:
        a.seed(["alice", "ben"], {"atlas": ["alice", "ben"]})
        d = a.create("alice", "atlas", "synthetic", "c")["doc"]
        draft = a.draft(
            "alice", d, io.BytesIO(b"v" * 131072), None, "fixture", "upload"
        )["draft"]
        a.review("alice", d, draft, "review")
        v = a.publish("alice", d, draft, None, "pub")["version"]
        a.rule("alice", d, "p:ben", "read", True, None, "grant")
        old = backup(a, root / "old")
        a.rule("alice", d, "p:ben", "read", False, None, "revoke")
        started = time.perf_counter_ns()
        current = backup(a, root / "approved")
        r["backup_ns"] = time.perf_counter_ns() - started
        r["checkpoint"] = a.checkpoint()
    finally:
        a.stop()
    restore(root / "old", root / "stale", old)
    try:
        release_restore(root / "stale", root / "approved", current)
    except ValueError:
        r["stale_restore_fenced"] = True
    else:
        raise AssertionError("Stale snapshot released")
    started = time.perf_counter_ns()
    restore(root / "approved", root / "restored", current)
    release_restore(root / "restored", root / "approved", current)
    a = Office(root / "restored", workers=0)
    try:
        assert a.read("alice", d, v) == b"v" * 131072
        try:
            a.read("ben", d, v)
        except Rejected:
            r["revoked_read_denied"] = True
        else:
            raise AssertionError("Lost revocation")
        r.update(
            restore_to_verified_read_ns=time.perf_counter_ns() - started,
            objects=1,
            object_bytes=131072,
            result="PASS",
        )
    finally:
        a.stop()
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    ns = p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        results = run(Path(d))
    with ns.out.open("x") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
