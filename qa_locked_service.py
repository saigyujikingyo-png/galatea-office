"""Run the six-pair HTTP or dedicated legacy fixture inside an isolated GPU container."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from blackwell import inspect
from compare_office_live import run

BASE = "http://127.0.0.1:18984"


def main(model, out, task="paired"):
    inspect(model)
    out.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    cmd = [
        sys.executable,
        "-m",
        "vllm.entrypoints.openai.api_server",
        "--model",
        str(model),
        "--served-model-name",
        "office-qwen-nvfp4",
        "--host",
        "127.0.0.1",
        "--port",
        "18984",
        "--tensor-parallel-size",
        "1",
        "--max-model-len",
        "2048",
        "--max-num-seqs",
        "4",
        "--gpu-memory-utilization",
        "0.5",
        "--enable-prefix-caching",
        "--enforce-eager",
        "--generation-config",
        "vllm",
        "--enable-prompt-tokens-details",
    ]
    if task == "kernels":
        (out / "trace").mkdir()
        cmd.extend(
            [
                "--profiler-config",
                json.dumps(
                    {"profiler": "torch", "torch_profiler_dir": str(out / "trace")}
                ),
            ]
        )
    with (out / "server.log").open("x") as f:
        p = subprocess.Popen(
            cmd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True
        )
        receipt = {"ready": False, "exit": None}
        try:
            for _ in range(240):
                if p.poll() is not None:
                    raise RuntimeError("Local fixture server exited")
                try:
                    with urllib.request.urlopen(BASE + "/health", timeout=1) as r:
                        if r.status == 200:
                            break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise TimeoutError("Local fixture server readiness")
            receipt.update(ready=True, startup_s=time.monotonic() - start)
            if task == "prefix":
                from verify_prefix import run as prefix

                result = prefix(18984)
                (out / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n"
                )
                rows = result["rows"]
                return (
                    0
                    if len(rows) == 6
                    and all(
                        r["answer"].strip() == "18" and r["finish_reason"] == "stop"
                        for r in rows
                    )
                    and all(
                        r["reported_cached_tokens"] == expected
                        for r in rows
                        for label, expected in (("shared", 448), ("different_case", 64))
                        if r["condition"] == label
                    )
                    else 2
                )
            if task == "kernels":
                from gpu_witness import run as witness

                result = witness(18984, out / "trace")
                (out / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n"
                )
                return (
                    0
                    if result["explicit_fp4_gemm_events"]
                    and result["completion"].strip() == "18"
                    else 2
                )
            return run(
                argparse.Namespace(
                    source=Path(__file__).resolve().parent,
                    out=out / "paired",
                    base_url=BASE + "/v1",
                    model="office-qwen-nvfp4",
                )
            )
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.wait(30)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(10)
            receipt["exit"] = p.returncode
            (out / "supervision.json").write_text(json.dumps(receipt))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--model", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--task", choices=("paired", "prefix", "kernels"), default="paired")
    ns = a.parse_args()
    raise SystemExit(main(ns.model, ns.out, ns.task))
