"""Single-owner Qwen model loop. SQLite workers submit concurrent independent turns."""
import hashlib
import json
import os
import queue
import threading
import uuid
import time
from office_compute import FairQueue, InputRejected
from concurrent.futures import Future
from dataclasses import dataclass

from central import Obsolete
from inference import data_json, messages
from office_kv import Branch


def render(run, tokenizer):
    chat = messages(run)
    body = chat[1]["content"]
    team = [f for f in run["facts"] if f["audience"] == "team"]
    public = data_json({"case": run["subject"], "team_facts": team})[:-1] + ","
    if not body.startswith(public):
        raise ValueError("Office template and scope boundary disagree")
    text = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    if set(tokenizer.encode(body, add_special_tokens=False)) & set(getattr(tokenizer, "all_special_ids", ())):
        raise InputRejected("Untrusted content contains a special token")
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
                 distribution_probe=False, native_snapshots=True, private=False, output_budget=192):
        if not 128 <= context <= 32768 or not 1 <= output_budget < context or private and native_snapshots:
            raise ValueError("Invalid native profile")
        self.context,self.output_budget,self.private=context,output_budget,private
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
                          gpu_memory_utilization=gpu_util, enforce_eager=True, enable_prefix_caching=not private,
                          async_scheduling=False, **({"scheduler_cls":"office_scheduler.OfficeScheduler"} if native_snapshots else {}),
                          seed=17, disable_log_stats=True, max_logprobs=-1 if distribution_probe else 20)
        self.engine = LLMEngine.from_engine_args(args, enable_multiprocessing=False)
        self.native_snapshots = native_snapshots
        self.scheduler = self.engine.engine_core.engine_core.scheduler
        self.tokenizer = self.engine.get_tokenizer()
        self.room = uuid.uuid4().hex

    def submit(self, external, run, *, max_tokens=None, managed=True, min_tokens=0, full_distribution=False):
        tokens, public = render(run, self.tokenizer)
        max_tokens = max_tokens if max_tokens is not None else run.get("output_budget", self.output_budget)
        if type(max_tokens) is not int or not 1 <= max_tokens <= self.context or len(tokens)+max_tokens > self.context:
            raise InputRejected("Mandatory prompt and reserved output exceed context")
        salt = hashlib.sha256(json.dumps([self.room, run["subject"]]).encode()).hexdigest()
        params = self.sampling(temperature=0, max_tokens=max_tokens, min_tokens=min_tokens,
                               logprobs=-1 if full_distribution else None)
        prompt = {"prompt_token_ids": tokens}
        if not self.private:
            prompt["cache_salt"] = salt
        internal = self.engine.add_request(external, prompt, params)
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

    def __init__(self, load, on_first_text=None, on_abort=None, *, capacity=(32,16,4), active_limit=4,
                 request_timeout=60, wait_ready=True):
        if not 1<=active_limit<=16 or not 0<request_timeout<=3600:
            raise ValueError("Invalid compute limits")
        self.load,self.on_first_text,self.on_abort=load,on_first_text,on_abort
        self.q=FairQueue(*capacity)
        self.ready=Future()
        self.cv=threading.Condition()
        self.closed=False
        self.active_limit,self.timeout=active_limit,request_timeout
        self.callback_errors=self.overload=0
        self.thread=threading.Thread(target=self._own,name="office-compute-owner",daemon=True)
        self.thread.start()
        if wait_ready:self.ready.result(timeout=180)

    def health(self):
        with self.cv:
            return dict(status="unavailable" if self.closed else "ready" if self.ready.done() else "starting",
                        waiting=len(self.q.waiting),active=len(self.q.active),overload=self.overload,
                        callback_errors=self.callback_errors)

    def generate(self,run,current):
        job=Pending(uuid.uuid4().hex,run,current,Future())
        job.deadline=time.monotonic()+self.timeout
        with self.cv:
            if self.closed:raise RuntimeError("Resident backend unavailable")
            try:self.q.add(job)
            except queue.Full:
                self.overload+=1
                raise
            self.cv.notify()
        try:return job.future.result(timeout=self.timeout)
        except TimeoutError:
            job.future.cancel()
            raise

    def close(self):
        with self.cv:
            self.closed=True;self.cv.notify_all()
        self.thread.join(20)
        if self.thread.is_alive():raise TimeoutError("Backend did not stop within its bound")

    def _callback(self,fn,*args):
        if fn:
            try:fn(*args)
            except Exception:self.callback_errors+=1

    @staticmethod
    def _live(job):
        return not job.future.cancelled() and time.monotonic()<job.deadline and job.current()

    def _complete(self,job,result=None,error=None):
        with self.cv:
            self.q.done(job.uid)
            if not job.future.done():
                if error:job.future.set_exception(error)
                else:job.future.set_result(result)

    def _own(self):
        engine=None
        failure=RuntimeError("Resident backend closed")
        try:
            engine=self.load()
            self.ready.set_result(True)
            while True:
                with self.cv:
                    self.cv.wait_for(lambda:self.closed or self.q.waiting or self.q.active)
                    if self.closed:return
                    batch=[]
                    while self.q.waiting and len(self.q.active)<self.active_limit:
                        batch.append(self.q.pop())
                for job in batch:
                    try:
                        if not self._live(job):raise Obsolete("Obsolete at admission")
                        engine.submit(job.uid,job.run)
                    except Exception as e:
                        self._complete(job,error=e)
                        if getattr(engine,"dead",False):raise
                with self.cv:active=list(self.q.active.values())
                for job in active:
                    if not self._live(job):
                        signal=job.run.get("_revoked")
                        if signal and signal.reason=="revision":engine.revise(job.uid)
                        else:engine.abort(job.uid)
                        self._callback(self.on_abort,job.run)
                        self._complete(job,error=Obsolete("Stopped at step boundary"))
                with self.cv:
                    if not self.q.active:continue
                # Checking live reserves at most this one forward. The commit fence checks again.
                for out in engine.step():
                    with self.cv:job=self.q.active.get(out.request_id)
                    if not job:continue
                    choice=out.outputs[0]
                    if choice.text and not job.started and self._live(job):
                        job.started=True
                        self._callback(self.on_first_text,job.run,choice.text)
                    if out.finished:
                        if not self._live(job):self._complete(job,error=Obsolete("Stopped at delivery"))
                        elif choice.finish_reason!="stop" or not choice.text.strip():
                            self._complete(job,error=ValueError("Incomplete model result"))
                        else:self._complete(job,result=choice.text)
        except BaseException as exc:
            failure=exc
            if not self.ready.done():self.ready.set_exception(exc)
        finally:
            with self.cv:
                self.closed=True
                for job in list(self.q.active.values())+list(self.q.waiting):
                    self._complete(job,error=failure)
                self.q.waiting.clear()
            if engine is not None:engine.close()

class SupervisedResident:
    """Start a replacement for future work only after the previous owner exits."""
    name=ResidentOffice.name
    uses_commit_signal=True

    def __init__(self,load,*,window=60):
        self.load,self.window=load,window
        self.lock=threading.Lock()
        self.closed=False
        self.starts=[time.monotonic()]
        self.resident=ResidentOffice(load,wait_ready=False)

    def generate(self,run,current):
        with self.lock:
            if self.closed or not current():raise Obsolete("Closed or obsolete before admission")
            if self.resident.closed:
                now=time.monotonic()
                self.starts=[s for s in self.starts if now-s<self.window]
                if self.resident.thread.is_alive() or len(self.starts)>=2:
                    raise RuntimeError("Worker unavailable; defer new work")
                self.starts.append(now)
                self.resident=ResidentOffice(self.load,wait_ready=False)
            resident=self.resident
        return resident.generate(run,current)

    def health(self):
        with self.lock:
            return {**self.resident.health(),"starts_in_window":sum(time.monotonic()-s<self.window for s in self.starts)}

    def close(self):
        with self.lock:self.closed=True;resident=self.resident
        resident.close()
