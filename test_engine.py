import threading
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from central import Central, Obsolete, Rejected
from office_kv import Branch, SnapshotPool
from office_resident import ResidentOffice, render


class FakePool:
    def __init__(self, n=12):
        self.blocks = [SimpleNamespace(block_id=i, ref_cnt=0, block_hash=f"h{i}", is_null=False) for i in range(n)]

    def touch(self, blocks):
        for block in blocks:
            block.ref_cnt += 1

    def free_blocks(self, blocks):
        for block in blocks:
            block.ref_cnt -= 1
            assert block.ref_cnt >= 0

    def get_num_free_blocks(self):
        return sum(b.ref_cnt == 0 for b in self.blocks)


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.native = FakePool()
        self.pool = SnapshotPool(self.native, 4, 8)
        self.tokens = list(range(15))
        self.hashes = ["h0", "h1", "h2"]
        self.branch = Branch("room", "order", "sales", "job", 9)
        self.pool.capture(self.branch, self.tokens, self.hashes, self.native.blocks, 15)

    def test_changed_token_requires_whole_earliest_changed_block(self):
        for pos, expected in [(0,0),(3,0),(4,1),(10,2),(14,3)]:
            with self.subTest(pos=pos):
                ids = self.tokens.copy()
                ids[pos] += 200
                self.assertEqual(len(self.pool.match(self.branch, ids, self.hashes)[1]), expected)

    def test_peer_cannot_extend_past_either_public_boundary(self):
        for bound, n in [(3,0),(7,1),(9,2),(14,2)]:
            peer = Branch("room","order","buyer","another",bound)
            self.assertEqual(len(self.pool.match(peer,self.tokens,self.hashes)[1]),n)
        other_room = Branch("another","order","sales","job",12)
        self.assertFalse(self.pool.match(other_room,self.tokens,self.hashes)[1])

    def test_hash_mismatch_and_null_page(self):
        self.assertEqual(len(self.pool.match(self.branch,self.tokens,["h0","other","h2"])[1]),1)
        self.native.blocks[0].is_null = True
        self.assertFalse(self.pool.match(self.branch,self.tokens,self.hashes)[1])

    def test_no_uncomputed_or_final_logit_block(self):
        self.pool.clear()
        self.pool.capture(self.branch,self.tokens,self.hashes,self.native.blocks,7)
        self.assertEqual(len(self.pool.match(self.branch,self.tokens,self.hashes)[1]),1)
        self.assertFalse(self.pool.match(self.branch,self.tokens[:4],self.hashes)[1])

    def test_leases_and_native_request_have_independent_refs(self):
        pages = self.pool.match(self.branch,self.tokens,self.hashes)[1]
        self.native.touch(pages)
        self.pool.capture(self.branch,self.tokens,self.hashes,self.native.blocks,8)
        self.pool.clear()
        self.assertEqual([b.ref_cnt for b in pages],[1,1,1])
        self.native.free_blocks(pages)
        self.assertEqual(self.native.get_num_free_blocks(),12)

    def test_budget_lru_and_pressure_return_all_refs(self):
        for i in range(8):
            b=Branch("room",str(i),"s","t",12)
            self.pool.capture(b,self.tokens,self.hashes,self.native.blocks[i:i+3],15)
            self.assertLessEqual(self.pool.refs,8)
        self.assertNotIn(self.branch.owner,self.pool.entries)
        self.pool.relieve(12)
        self.assertEqual(self.pool.refs,0)
        self.assertEqual(self.native.get_num_free_blocks(),12)

    def test_private_fields_excluded_from_claimed_public_tokens(self):
        class Tokenizer:
            def apply_chat_template(self, chat, **kwargs):
                return chat[0]["content"] + chat[1]["content"] + "<assistant>"
            def encode(self, text, **kwargs):
                return list(map(ord,text))
        run = dict(subject="case", facts=[dict(audience="sales",text='Private "desk": 42')],
                   owner="sales", topics=["eta"], question="When?")
        ids, end = render(run,Tokenizer())
        self.assertTrue("".join(map(chr,ids[end:])).startswith('"desk":'))
        self.assertNotIn("Private","".join(map(chr,ids[:end])))

    def test_two_branch_snapshots_count_a_shared_physical_page_once(self):
        peer = Branch("room","order","buyer","other",9)
        self.pool.capture(peer,self.tokens,self.hashes,self.native.blocks,12)
        self.assertEqual(self.pool.refs,3)
        self.assertEqual([b.ref_cnt for b in self.native.blocks[:3]],[1,1,1])
        self.pool.clear()
        self.assertEqual(self.native.get_num_free_blocks(),12)

    def test_pending_revision_survives_managed_churn_but_yields_under_pressure_or_expiry(self):
        now = [1.]
        self.pool.clear()
        self.pool = SnapshotPool(self.native,4,3,clock=lambda:now[0])
        self.pool.capture(self.branch,self.tokens,self.hashes,self.native.blocks,12)
        self.pool.protect(self.branch.owner)
        peer=Branch("room","different","buyer","other",9)
        self.pool.capture(peer,self.tokens,self.hashes,self.native.blocks[4:],12)
        self.assertIn(self.branch.owner,self.pool.entries)
        self.assertNotIn(peer.owner,self.pool.entries)
        now[0] += 31
        self.pool.capture(peer,self.tokens,self.hashes,self.native.blocks[4:],12)
        self.assertNotIn(self.branch.owner,self.pool.entries)
        self.pool.protect(peer.owner)
        self.pool.relieve(12)
        self.assertEqual(self.pool.refs,0)


class ResidentTests(unittest.TestCase):
    def test_only_committed_relevant_facts_signal_the_running_model(self):
        started, release = threading.Event(), threading.Event()
        class Observed:
            name = "observed"
            uses_commit_signal = True
            def generate(self, run, current):
                if run["version"] == 1:
                    self.signal = run["_revoked"]
                    started.set()
                    if not release.wait(4):
                        raise TimeoutError("test update")
                return "current"
        engine = Observed()
        with tempfile.TemporaryDirectory() as tmp:
            host = Central(Path(tmp)/"office.sqlite",engine,workers=1)
            try:
                def write(actor, nonce, subject, topic, scope, expected=0):
                    return host.command(actor,dict(op="say",id=nonce,case=subject,topic=topic,
                        text="value",scope=scope,expected=expected))
                host.command("sales",dict(op="ask",id="start",case="C",text="eta?",topics=["eta"],wait=False))
                self.assertTrue(started.wait(2))
                write("procurement","private","C","eta","me")
                write("sales","wrong-case","D","eta","team")
                write("sales","wrong-topic","C","qty","team")
                with self.assertRaises(Rejected):
                    write("sales","conflict","C","eta","team",55)
                self.assertFalse(engine.signal.is_set())
                write("procurement","new","C","eta","team")
                self.assertTrue(engine.signal.is_set())
                self.assertEqual(write("procurement","new","C","eta","team")["event"],4)
            finally:
                release.set()
                host.stop()

    def test_stale_job_aborted_at_completed_forward_and_next_uid_survives(self):
        first, writable = threading.Event(), threading.Event()
        live = threading.Event()
        live.set()
        class Engine:
            def __init__(self):
                self.jobs = {}
                self.aborts = []
            def submit(self, uid, run):
                self.jobs[uid] = run
            def step(self):
                first.set()
                if not writable.wait(5):
                    raise TimeoutError("test setup")
                out=[]
                for uid, run in list(self.jobs.items()):
                    done=run["id"] == 2
                    out.append(SimpleNamespace(request_id=uid,finished=done,
                               outputs=[SimpleNamespace(text="new" if done else "draft", finish_reason="stop" if done else None)]))
                    if done:
                        del self.jobs[uid]
                return out
            def abort(self, uid):
                self.aborts.append(uid)
                del self.jobs[uid]
            def close(self):
                self.closed=True
        backend=Engine()
        desk=ResidentOffice(lambda:backend)
        try:
            with ThreadPoolExecutor(2) as threads:
                old=threads.submit(desk.generate,{"id":1},live.is_set)
                self.assertTrue(first.wait(3))
                live.clear()
                new=threads.submit(desk.generate,{"id":2},lambda:True)
                writable.set()
                with self.assertRaises(Obsolete):
                    old.result(5)
                self.assertEqual(new.result(5),"new")
            self.assertEqual(len(backend.aborts),1)
        finally:
            writable.set()
            desk.close()
        self.assertTrue(backend.closed)
