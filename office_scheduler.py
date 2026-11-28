"""In-process vLLM 0.18 scheduler for versioned office tasks on one full-attention GPU."""
from vllm.v1.core.kv_cache_manager import KVCacheBlocks
from vllm.v1.core.sched.scheduler import Scheduler
from vllm.v1.core.single_type_kv_cache_manager import FullAttentionManager

from office_kv import SnapshotPool


class OfficeScheduler(Scheduler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        manager = self.kv_cache_manager
        groups = manager.coordinator.single_type_managers
        if (len(groups) != 1 or type(groups[0]) is not FullAttentionManager
                or groups[0].block_size != self.block_size or not manager.enable_caching
                or self.scheduler_config.async_scheduling or self.connector is not None
                or self.vllm_config.speculative_config is not None
                or self.vllm_config.parallel_config.world_size != 1):
            raise ValueError("Office snapshots require synchronous single-GPU full attention and local APC")
        pool = manager.block_pool
        self.pages = SnapshotPool(pool, self.block_size, min(256, (pool.num_gpu_blocks - 1) // 4))
        self.mode = "office"
        self.branches = {}
        self.saved_count = {}
        self.lookups = {}
        self.observer = None
        self._stock_lookup = manager.get_computed_blocks
        # This is the instance called by upstream Scheduler.schedule immediately
        # before its normal allocate_slots. Upstream attaches and references the pages.
        manager.get_computed_blocks = self._lookup

    def bind(self, uid, branch):
        request = self.requests[uid]
        if (uid in self.branches or request.num_computed_tokens != 0
                or request.prompt_token_ids is None or request.prompt_embeds is not None
                or request.mm_features or request.lora_request is not None
                or request.resumable or request.pooling_params is not None
                or branch.public_tokens < 0 or branch.public_tokens > len(request.prompt_token_ids)):
            raise ValueError("Expected a fresh plain-text office request")
        self.branches[uid] = branch

    def _lookup(self, request):
        native, native_tokens = self._stock_lookup(request)
        branch = self.branches.get(request.request_id)
        if branch is None:
            return native, native_tokens
        source = "stock"
        selected, tokens = native, native_tokens
        if self.mode == "office" and not request.skip_reading_prefix_cache:
            _, pages = self.pages.match(branch, request.prompt_token_ids, request.block_hashes)
            # Unattributed APC blocks can serve this case's public prompt.
            # Only a matching desk/task snapshot may extend into private text.
            public_blocks = min(native_tokens, branch.public_tokens) // self.block_size
            if pages and len(pages) >= public_blocks:
                selected, tokens = KVCacheBlocks((pages,)), len(pages) * self.block_size
                source = "snapshot"
            elif public_blocks * self.block_size < native_tokens:
                selected = KVCacheBlocks((native.blocks[0][:public_blocks],)) if public_blocks else self.kv_cache_manager.empty_kv_cache_blocks
                tokens = public_blocks * self.block_size
        if self.observer:
            self.lookups[request.request_id] = (source, tuple(b.block_id for b in selected.blocks[0]), tokens)
        return selected, tokens

    def schedule(self):
        # Leases are expendable when they would prevent new work. Native active
        # request references survive eviction of the snapshot's own reference.
        if self.pages.entries:
            reserve = min(self.pages.pool.num_gpu_blocks - 1,
                          (self.max_model_len + self.block_size - 1) // self.block_size)
            self.pages.relieve(reserve)
        return super().schedule()

    def update_from_output(self, scheduler_output, model_runner_output):
        finished_rows = []
        for uid, count in scheduler_output.num_scheduled_tokens.items():
            request = self.requests.get(uid)
            branch = self.branches.get(uid)
            if not request or not branch or uid not in model_runner_output.req_id_to_index:
                continue
            end = request.num_computed_tokens
            prompt = request.prompt_token_ids
            computed = min(len(prompt), end)
            new_blocks = min(self.pages.limit, computed // self.block_size)
            capture = self.mode == "office" and new_blocks > self.saved_count.get(uid, 0)
            blocks = ()
            if capture or self.observer:
                blocks = tuple(self.kv_cache_manager.get_blocks(uid).blocks[0])
            finished_rows.append((uid, branch, request, end - count, end, computed, new_blocks, capture, blocks))
        # The runner has returned the same UID and the stock update must succeed.
        # Ended requests may have released their blocks. On this synchronous
        # owner thread the block pool cannot reallocate them before our touch.
        result = super().update_from_output(scheduler_output, model_runner_output)
        for uid, branch, request, start, end, computed, new_blocks, capture, blocks in finished_rows:
            # The successor now owns its native request references. A revision
            # handoff no longer needs priority over other waiting office work.
            self.pages.handoffs.pop(branch.owner, None)
            if capture and not request.num_nans_in_logits:
                self.pages.capture(branch, request.prompt_token_ids, request.block_hashes, blocks, computed)
                self.saved_count[uid] = new_blocks
            if self.observer:
                hit = self.lookups.pop(uid, None)
                self.observer(dict(uid=uid, start=start, end=end, prompt=len(request.prompt_token_ids),
                                   prompt_rows=max(0, computed - start), lookup=hit,
                                   physical_blocks=[b.block_id for b in blocks]))
            if uid not in self.requests:
                self._forget(uid)
        return result

    def _forget(self, uid):
        self.branches.pop(uid, None)
        self.saved_count.pop(uid, None)
        self.lookups.pop(uid, None)

    def finish_requests(self, request_ids, finished_status):
        done = super().finish_requests(request_ids, finished_status)
        for uid, _ in done:
            self._forget(uid)
        return done

    def reset_prefix_cache(self, *args, **kwargs):
        self.pages.clear()
        self.saved_count.clear()
        return super().reset_prefix_cache(*args, **kwargs)

    def shutdown(self):
        self.pages.clear()
        super().shutdown()
