"""Bounded leases on immutable full-attention KV pages from a single engine."""
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic


@dataclass(frozen=True)
class Branch:
    room: str
    case: str
    desk: str
    task: str
    public_tokens: int

    @property
    def owner(self):
        return self.room, self.case, self.desk, self.task


@dataclass(frozen=True)
class Snapshot:
    branch: Branch
    tokens: tuple
    hashes: tuple
    blocks: tuple
    physical_hashes: tuple


class SnapshotPool:
    """Each saved reference is paired with one native touch/free on the scheduler thread."""

    def __init__(self, block_pool, block_size, limit, clock=monotonic):
        self.pool = block_pool
        self.size = block_size
        self.limit = max(0, limit)
        self.entries = OrderedDict()
        self.users = {}
        self.handoffs = {}
        self.clock = clock

    @property
    def refs(self):
        return len(self.users)

    def _acquire(self, blocks):
        first = []
        for block in blocks:
            ident = block.block_id
            if ident not in self.users:
                first.append(block)
            self.users[ident] = self.users.get(ident, 0) + 1
        self.pool.touch(first)

    def _release(self, blocks):
        last = []
        for block in blocks:
            ident = block.block_id
            self.users[ident] -= 1
            if self.users[ident] == 0:
                last.append(block)
                del self.users[ident]
        self.pool.free_blocks(last)

    def _drop(self, key):
        snapshot = self.entries.pop(key)
        self.handoffs.pop(key, None)
        self._release(reversed(snapshot.blocks))

    def protect(self, owner):
        if owner in self.entries:
            self.handoffs[owner] = self.clock() + 30

    def _victim(self):
        now = self.clock()
        return next((k for k in self.entries if self.handoffs.get(k, 0) <= now), None)

    def clear(self):
        for key in tuple(self.entries):
            self._drop(key)

    def relieve(self, reserve):
        while self.entries and self.pool.get_num_free_blocks() < reserve:
            self._drop(self._victim() or next(iter(self.entries)))

    def capture(self, branch, tokens, hashes, blocks, completed):
        n = min(self.limit, completed // self.size, len(tokens) // self.size, len(hashes), len(blocks))
        if not n:
            return
        pages = tuple(blocks[:n])
        if any(b.is_null or b.block_hash is None for b in pages):
            return
        key = branch.owner
        old = self.entries.get(key)
        if (old and old.blocks == pages and old.hashes == tuple(hashes[:n])
                and old.tokens == tuple(tokens[:n * self.size]) and old.branch == branch):
            self.entries.move_to_end(key)
            return
        # The live request can finish in this step. Acquire the new references
        # before dropping the old version (their physical pages may overlap).
        self._acquire(pages)
        if old:
            self._drop(key)
        # Workers sharing a page share one lease on it. Limit metadata separately
        # so arbitrarily many identical inputs cannot create unlimited handles.
        max_handles = min(128, self.limit)
        while self.refs > self.limit or len(self.entries) >= max_handles:
            victim = self._victim()
            if victim is None:
                if len(self.entries) >= max_handles:
                    self._release(reversed(pages[:n]))
                    return
                n -= 1
                self._release((pages[n],))
            else:
                self._drop(victim)
        if n:
            self.entries[key] = Snapshot(branch, tuple(tokens[:n*self.size]), tuple(hashes[:n]), pages[:n], tuple(p.block_hash for p in pages[:n]))

    def match(self, branch, tokens, hashes):
        # The last prompt token must be evaluated to obtain next-token logits.
        max_blocks = min(max(0, len(tokens) - 1) // self.size, len(hashes))
        best_key, best_pages = None, ()
        for key, snapshot in reversed(self.entries.items()):
            if key[:2] != branch.owner[:2]:
                continue
            limit = min(max_blocks, len(snapshot.blocks))
            if key != branch.owner:
                limit = min(limit, branch.public_tokens // self.size, snapshot.branch.public_tokens // self.size)
            if limit <= len(best_pages):
                continue
            count = 0
            while count < limit:
                page = snapshot.blocks[count]
                offset = count * self.size
                if (page.ref_cnt < 1 or page.is_null or page.block_hash is None
                        or page.block_hash != snapshot.physical_hashes[count]
                        or hashes[count] != snapshot.hashes[count]
                        or tuple(tokens[offset:offset + self.size]) != snapshot.tokens[offset:offset + self.size]):
                    break
                count += 1
            if count > len(best_pages):
                best_key, best_pages = key, snapshot.blocks[:count]
        if best_key is not None:
            self.entries.move_to_end(best_key)
        return best_key, best_pages
