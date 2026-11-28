"""Pinned NVIDIA FP4 checkpoint acquisition and single-GPU vLLM launch."""
import argparse
import hashlib
import json
import re
import struct
import subprocess
from pathlib import Path


LOCK = json.loads(Path(__file__).with_name("model-lock.json").read_text(encoding="utf-8"))


def verify_file(path, meta):
    n = meta["bytes"]
    if not path.is_file() or path.stat().st_size != n:
        raise ValueError(f"size or file missing: {path.name}")
    if "sha256" in meta:
        digest, expected = hashlib.sha256(), meta["sha256"]
    else:
        digest = hashlib.sha1(f"blob {n}\0".encode(), usedforsecurity=False)
        expected = meta["git_blob_sha1"]
    with path.open("rb") as file:
        for block in iter(lambda: file.read(4 * 1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f"digest mismatch: {path.name}")


def fetch(directory, rate):
    if rate and not re.fullmatch(r"[1-9][0-9]*[kKmMgG]?", rate):
        raise ValueError("rate must be a positive curl transfer rate")
    directory.mkdir(parents=True, exist_ok=True)
    for name, meta in LOCK["files"].items():
        target = directory / name
        if target.exists():
            verify_file(target, meta)
            continue
        part = target.with_name(target.name + ".part")
        if not part.exists() or part.stat().st_size < meta["bytes"]:
            url = f"https://huggingface.co/{LOCK['repo']}/resolve/{LOCK['revision']}/{name}"
            cmd = ["curl", "--disable", "--fail", "--show-error", "--silent", "--location",
                   "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
                   "--max-time", "7200", "--retry", "2", "--retry-delay", "2", "--continue-at", "-"]
            if rate:
                cmd.extend(["--limit-rate", rate])
            subprocess.run([*cmd, "--output", str(part), url], check=True)
        verify_file(part, meta)
        if target.exists():
            raise FileExistsError(target)
        part.rename(target)
        print(f"verified {name} {meta['bytes']}", flush=True)


def inspect(directory, hash_files=True):
    if hash_files:
        for name, meta in LOCK["files"].items():
            verify_file(directory / name, meta)
    config = json.loads((directory / "config.json").read_text())["quantization_config"]
    quant = json.loads((directory / "hf_quant_config.json").read_text())["quantization"]
    if config.get("quant_algo") != "NVFP4" or config.get("quant_method") != "modelopt" or quant.get("group_size") != 16:
        raise ValueError("wrong NVFP4 format")
    tensors = {}
    for shard in (directory / n for n in LOCK["files"] if n.endswith(".safetensors")):
        with shard.open("rb") as file:
            size = struct.unpack("<Q", file.read(8))[0]
            if not 2 < size < 16 * 1024 * 1024:
                raise ValueError("invalid safetensors header")
            tensors.update(json.loads(file.read(size)))
    groups = 0
    for layer in range(36):
        for name in ("self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj", "self_attn.o_proj",
                     "mlp.gate_proj", "mlp.up_proj", "mlp.down_proj"):
            head = f"model.layers.{layer}.{name}."
            packed, block = tensors[head+"weight"], tensors[head+"weight_scale"]
            outer, inner = packed["shape"]
            if (packed["dtype"] != "U8" or block["dtype"] != "F8_E4M3"
                    or block["shape"] != [outer, inner // 8]
                    or any(tensors[head+k]["dtype"] != "F32" or tensors[head+k]["shape"] not in ([], [1])
                           for k in ("weight_scale_2", "input_scale"))):
                raise ValueError(f"unexpected packed/scale layout: {head}")
            groups += 1
    return dict(repo=LOCK["repo"], revision=LOCK["revision"], files=len(LOCK["files"]),
                bytes=sum(v["bytes"] for v in LOCK["files"].values()), nvfp4_projections=groups,
                checkpoint_kv_hint=quant.get("kv_cache_quant_algo"), lm_head=tensors["lm_head.weight"]["dtype"])


def board(gpu):
    cmd = ["nvidia-smi", "-i", str(gpu), "--query-gpu=name,compute_cap,memory.total,memory.free",
           "--format=csv,noheader,nounits"]
    row = subprocess.check_output(cmd, text=True).strip().split(",")
    name, cap, total, free = (v.strip() for v in row)
    if cap not in {"10.0", "10.3", "12.0", "12.1"}:
        raise RuntimeError(f"outside this Blackwell profile: {name}, {cap}")
    return {"name": name, "capability": cap, "total_mib": int(total), "free_mib": int(free)}


def serve(directory, args):
    if not 0.1 <= args.gpu_util <= 0.8 or not 1024 <= args.port <= 65535 or args.gpu < 0:
        raise ValueError("invalid GPU selection, memory fraction or port")
    print(json.dumps(inspect(directory)), flush=True)
    device = board(args.gpu)
    if device["free_mib"] < device["total_mib"] * args.gpu_util + 1536:
        raise RuntimeError("insufficient current GPU headroom for this requested fraction")
    image = LOCK["vllm_image"]
    mount = f"type=bind,src={directory.resolve()},dst=/model,readonly"
    if not re.fullmatch(r"office-[a-z0-9-]{1,54}", args.name):
        raise ValueError("container name must start with office-")
    cmd=["docker","run","--platform","linux/amd64","--name",args.name,"--gpus",f"device={args.gpu}",
         "--label",f"galatea.office.run={args.name}","--label",f"galatea.office.revision={LOCK['revision']}",
         "--publish",f"127.0.0.1:{args.port}:8000","--shm-size","1g","--cpus","6",
         "--mount",mount,"-e","HF_HUB_OFFLINE=1","-e","VLLM_NO_USAGE_STATS=1"]
    if not args.retain_container:
        cmd.insert(2, "--rm")
    if args.profile_dir:
        args.profile_dir.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--mount",f"type=bind,src={args.profile_dir.resolve()},dst=/traces"])
    cmd.extend([image,"/model","--served-model-name","office-qwen-nvfp4","--host","0.0.0.0",
                "--port","8000","--tensor-parallel-size","1","--max-model-len","2048","--max-num-seqs","4",
                "--gpu-memory-utilization",str(args.gpu_util),"--enable-prefix-caching","--enforce-eager",
                "--generation-config","vllm","--enable-prompt-tokens-details"])
    if args.profile_dir:
        cmd.extend(["--profiler-config",json.dumps({"profiler":"torch","torch_profiler_dir":"/traces"})])
    print(json.dumps({"device":device,"image":image,"exposed_on":"127.0.0.1","port":args.port}),flush=True)
    return subprocess.call(cmd)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="op", required=True)
    for op in ("fetch", "check", "serve"):
        item = sub.add_parser(op)
        item.add_argument("directory", type=Path)
        if op == "fetch":
            item.add_argument("--rate", help="optional curl bandwidth limit, e.g. 8M")
        if op == "serve":
            item.add_argument("--gpu",type=int,default=0)
            item.add_argument("--gpu-util",type=float,default=.50)
            item.add_argument("--port",type=int,default=18984)
            item.add_argument("--name",default="office-qwen-nvfp4")
            item.add_argument("--profile-dir",type=Path)
            item.add_argument("--retain-container",action="store_true",help="keep this run's container for local diagnosis")
    a=p.parse_args()
    if a.op=="fetch":
        fetch(a.directory, a.rate)
        print(json.dumps(inspect(a.directory, hash_files=False)))
    elif a.op=="check":
        print(json.dumps(inspect(a.directory)))
    else:
        raise SystemExit(serve(a.directory, a))
