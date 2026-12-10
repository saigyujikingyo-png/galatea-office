"""One offline single-GB10 synthetic smoke. Run only inside an allocated, isolated container."""

import argparse
import concurrent.futures
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from blackwell import verify_file
from office_hardware import Q4

EXAMPLES = (
    (
        "Return only the synthetic order's confirmed date. Order SP-013: confirmed on 2031-08-07.",
        "2031-08-07",
    ),
    ("仅返回合成采购单上的数量数字。获批数量为17。", "17"),
    (
        "架空の注文のコードだけ答えてください。承認済みコードは KITE-21 です。",
        "KITE-21",
    ),
)


def probe(model, out, port=18995):
    out.mkdir(parents=True, exist_ok=False)
    for name, meta in Q4["files"].items():
        verify_file(model / name, meta)
    board = (
        subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,compute_cap,driver_version",
                "--format=csv,noheader",
            ],
            text=True,
        )
        .strip()
        .splitlines()
    )
    if len(board) != 1 or "GB10" not in board[0] or "12.1" not in board[0]:
        raise RuntimeError("Spark acceptance requires an actual single GB10")
    cmd = [
        sys.executable,
        "-m",
        "sglang.launch_server",
        "--model-path",
        str(model),
        "--served-model-name",
        "qwen4-office",
        "--tp-size",
        "1",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--trust-remote-code",
        "--context-length",
        "2048",
        "--max-running-requests",
        "4",
        "--no-ple-offload-embedding",
        "--mem-fraction-static",
        "0.65",
        "--qsa-indexer-dtype",
        "fp8_e4m3",
        "--linear-attn-prefill-backend",
        "flashinfer",
        "--linear-attn-decode-backend",
        "flashinfer",
        "--mamba-ssm-dtype",
        "bfloat16",
        "--disable-radix-cache",
    ]
    address = "http://127.0.0.1:" + str(port)
    receipt = {
        "model": Q4["repo"],
        "revision": Q4["revision"],
        "expected_image": Q4["images"]["arm64"],
        "board": board,
        "case": "synthetic TP1 single GB10",
        "ready": False,
        "generations": [],
        "startup_ns": None,
        "status": "NOT_RUN",
    }

    def ask(i):
        question, expected = EXAMPLES[i]
        post = {
            "model": "qwen4-office",
            "messages": [{"role": "user", "content": question}],
            "temperature": 0,
            "max_tokens": 96,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = Request(
            address + "/v1/chat/completions",
            data=json.dumps(post).encode(),
            headers={"Content-Type": "application/json"},
        )
        start = time.perf_counter_ns()
        with urlopen(req, timeout=150) as response:
            reply = json.loads(response.read(131072))
        choice = reply["choices"][0]
        answer = choice["message"]["content"]
        return {
            "case": i,
            "expected": expected,
            "observed": answer,
            "elapsed_ns": time.perf_counter_ns() - start,
            "finish": choice["finish_reason"],
            "usage": reply["usage"],
            "correct": answer.strip() == expected and choice["finish_reason"] == "stop",
        }

    start = time.perf_counter_ns()
    with (out / "runtime.log").open("x") as f:
        process = subprocess.Popen(
            cmd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            for _ in range(600):
                if process.poll() is not None:
                    raise RuntimeError("Server exited during allocation")
                try:
                    with urlopen(address + "/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except (OSError, URLError):
                    pass
                time.sleep(1)
            else:
                raise TimeoutError("No healthy server in the startup window")
            receipt.update(ready=True, startup_ns=time.perf_counter_ns() - start)
            # The first request is cold. The next two run concurrently.
            receipt["generations"].append(ask(0))
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                receipt["generations"].extend(pool.map(ask, (1, 2)))
            receipt["status"] = (
                "PASS" if all(x["correct"] for x in receipt["generations"]) else "FAIL"
            )
        except Exception as exc:
            receipt["status"] = "FAIL"
            receipt["error_type"] = type(exc).__name__
            raise
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(45)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(10)
            receipt["server_exit_after_stop"] = process.returncode
            (out / "result.json").write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
            )
    return int(receipt["status"] != "PASS")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    raise SystemExit(probe(args.model, args.out))
