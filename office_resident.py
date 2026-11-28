"""Single-owner Qwen model loop. SQLite workers submit concurrent independent turns."""
import hashlib
import json
import os
import queue
import threading
import uuid
from concurrent.futures import Future
from dataclasses import dataclass

from central import Obsolete
from inference import messages
from office_kv import Branch


def render(run, tokenizer):
    chat = messages(run)
    body = chat[1]["content"]
    team = [f for f in run["facts"] if f["audience"] == "team"]
    public = json.dumps({"case": run["subject"], "team_facts": team},
                        ensure_ascii=False, separators=(",", ":"))[:-1] + ","
    if not body.startswith(public):
        raise ValueError("Office template and scope boundary disagree")
    text = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    pos = text.index(body)
    tokens = tokenizer.encode(text, add_special_tokens=False)
    prefix = tokenizer.encode(text[:pos] + public, add_special_tokens=False)
    common = 0
    for left, right in zip(tokens, prefix):
        if left != right:
            break
        common += 1
    return tokens, common


class NativeQwen:
    def __init__(self, model_path, *, gpu_util=.5, context=2048, blocks=None,
                 distribution_probe=False, native_snapshots=True):
        os.environ["VLLM_ENABLE_V1_MULTIPROCESSING"] = "0"
        from importlib.metadata import version
        if version("vllm").split("+")[0] != "0.18.0":
            raise ValueError("This scheduler targets vLLM 0.18.0")
        from vllm import EngineArgs, SamplingParams
        from vllm.v1.engine.llm_engine import LLMEngine
        from blackwell import inspect
        from pathlib import Path
        inspect(Path(model_path))
        self.sampling = SamplingParams
        args = EngineArgs(model=str(model_path), tensor_parallel_size=1, distributed_executor_backend="uni",
                          dtype="bfloat16", max_model_len=context, max_num_seqs=4, block_size=16,
                          max_num_batched_tokens=context, num_gpu_blocks_override=blocks,
                          gpu_memory_utilization=gpu_util, enforce_eager=True, enable_prefix_caching=True,
                          async_scheduling=False, scheduler_cls="office_scheduler.OfficeScheduler" if native_snapshots else None,
                          seed=17, disable_log_stats=True, max_logprobs=-1 if distribution_probe else 20)
        self.engine = LLMEngine.from_engine_args(args, enable_multiprocessing=False)
        self.native_snapshots = native_snapshots
        self.scheduler = self.engine.engine_core.engine_core.scheduler
        self.tokenizer = self.engine.get_tokenizer()
        self.room = uuid.uuid4().hex

    def submit(self, external, run, *, max_tokens=192, managed=True, min_tokens=0, full_distribution=False):
        tokens, public = render(run, self.tokenizer)
        salt = hashlib.sha256(json.dumps([self.room, run["subject"]]).encode()).hexdigest()
        params = self.sampling(temperature=0, max_tokens=max_tokens, min_tokens=min_tokens,
                               logprobs=-1 if full_distribution else None)
        internal = self.engine.add_request(external, {"prompt_token_ids": tokens, "cache_salt": salt}, params)
        try:
            if managed and self.native_snapshots:
                self.scheduler.bind(internal, Branch(self.room, run["subject"], run["owner"], str(run["id"]), public))
        except BaseException:
            self.engine.abort_request([external])
            raise
        return internal, tokens, public

    def step(self):
        return self.engine.step()

    def abort(self, uid):
        self.engine.abort_request([uid])

    def revise(self, uid):
        if self.native_snapshots and self.scheduler.mode == "office":
            for internal in self.engine.output_processor.external_req_ids.get(uid, ()):
                branch = self.scheduler.branches.get(internal)
                if branch is not None:
                    self.scheduler.pages.protect(branch.owner)
        self.abort(uid)

    def close(self):
        from vllm.distributed.parallel_state import cleanup_dist_env_and_memory
        try:
            self.engine.engine_core.shutdown()
        finally:
            cleanup_dist_env_and_memory()


@dataclass
class Pending:
    uid: str
    run: dict
    current: object
    future: Future
    started: bool = False


class ResidentOffice:
    """Fan in employee workers; the owner checks revisions between physical engine steps."""
    name = "office-resident-qwen3-8b-nvfp4-v1"
    uses_commit_signal = True

    def __init__(self, load, on_first_text=None, on_abort=None):
        self.load = load
        self.on_first_text = on_first_text
        self.on_abort = on_abort
        self.incoming = queue.Queue()
        self.ready = Future()
        self.lock = threading.Lock()
        self.closed = False
        self.thread = threading.Thread(target=self._own, name="office-model-owner")
        self.thread.start()
        self.ready.result()

    def generate(self, run, current):
        job = Pending(uuid.uuid4().hex, run, current, Future())
        with self.lock:
            if self.closed:
                raise RuntimeError("Resident model has closed")
            self.incoming.put(job)
        return job.future.result()

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.incoming.put(None)
        self.thread.join()

    def _admit(self, engine, jobs, job):
        try:
            if not job.current():
                raise Obsolete("Source changed before admission")
            engine.submit(job.uid, job.run)
        except Exception as exc:
            job.future.set_exception(exc)
            return
        jobs[job.uid] = job

    def _own(self):
        engine, jobs = None, {}
        failure = RuntimeError("Resident model closed")
        try:
            engine = self.load()
            self.ready.set_result(True)
            while True:
                while True:
                    try:
                        job = self.incoming.get(block=not jobs)
                    except queue.Empty:
                        break
                    if job is None:
                        return
                    self._admit(engine, jobs, job)
                # An event during a forward takes effect on its return. No stale
                # decode is scheduled again after this check, and SQLite retests delivery.
                for uid, job in list(jobs.items()):
                    if not job.current():
                        signal = job.run.get("_revoked")
                        if signal is not None and signal.reason == "revision":
                            engine.revise(uid)
                        else:
                            engine.abort(uid)
                        if self.on_abort:
                            self.on_abort(job.run)
                        del jobs[uid]
                        job.future.set_exception(Obsolete("Source changed at engine boundary"))
                if not jobs:
                    continue
                for out in engine.step():
                    job = jobs.get(out.request_id)
                    if job is None:
                        continue
                    choice = out.outputs[0]
                    if choice.text and not job.started and job.current():
                        job.started = True
                        if self.on_first_text:
                            self.on_first_text(job.run, choice.text)
                    if out.finished:
                        if not job.current():
                            job.future.set_exception(Obsolete("Source changed before delivery"))
                        elif choice.finish_reason != "stop" or not choice.text.strip():
                            job.future.set_exception(ValueError("No complete answer from the resident model"))
                        else:
                            job.future.set_result(choice.text)
                        del jobs[job.uid]
        except BaseException as exc:
            failure = exc
            if not self.ready.done():
                self.ready.set_exception(exc)
        finally:
            with self.lock:
                self.closed = True
                while not self.incoming.empty():
                    item = self.incoming.get_nowait()
                    if item is not None:
                        item.future.set_exception(failure)
            for job in jobs.values():
                if not job.future.done():
                    job.future.set_exception(failure)
            if engine is not None:
                engine.close()
