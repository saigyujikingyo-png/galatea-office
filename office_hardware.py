"""Stage only pinned public bytes. No model module is imported. Preflight never starts a GPU."""

import argparse
import json
import os
import platform
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from blackwell import verify_file

ROOT = Path(__file__).resolve().parent
Q4 = json.loads((ROOT / "hardware/qwen4-nvfp4.lock.json").read_text())


def stage(lock, directory, workers):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def one(pair):
        name, meta = pair
        p = directory / name
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not p.exists():
            q = p.with_name(p.name + ".partial")
            if not q.exists() or q.stat().st_size != meta["bytes"]:
                url = (
                    "https://huggingface.co/"
                    + lock["repo"]
                    + "/resolve/"
                    + lock["revision"]
                    + "/"
                    + name
                )
                subprocess.run(
                    [
                        "curl",
                        "--disable",
                        "--fail",
                        "--show-error",
                        "--silent",
                        "--location",
                        "--proto",
                        "=https",
                        "--proto-redir",
                        "=https",
                        "--retry",
                        "2",
                        "--connect-timeout",
                        "20",
                        "--max-time",
                        "5400",
                        "--continue-at",
                        "-",
                        "--output",
                        str(q),
                        url,
                    ],
                    check=True,
                )
            verify_file(q, meta)
            os.replace(q, p)
        else:
            verify_file(p, meta)
        print("verified", name, meta["bytes"], flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, lock["files"].items()))


def local_probe(argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired):
        return None


def preflight(lock, path, profile):
    gpu = local_probe(
        [
            "nvidia-smi",
            "--query-gpu=name,compute_cap,driver_version",
            "--format=csv,noheader",
        ]
    )
    boards = (
        gpu.stdout.strip().splitlines()
        if gpu is not None and gpu.returncode == 0
        else []
    )
    target = (
        (
            len(boards) == 2
            and all("RTX PRO 4000" in b and ", 12.0," in b for b in boards)
        )
        if profile == "dual-rtx"
        else (len(boards) == 1 and "GB10" in boards[0] and ", 12.1," in boards[0])
    )
    a = platform.machine()
    revision = lock["images"].get({"aarch64": "arm64", "x86_64": "amd64"}.get(a))
    image = f"{lock['container_repo']}@{revision}" if revision else None
    inspector = (
        local_probe(["docker", "image", "inspect", "--format", "{{.Id}}", image])
        if image
        else None
    )
    have = inspector is not None and inspector.returncode == 0
    missing = [f for f in lock["files"] if not (path / f).is_file()]
    if not missing:
        for f, m in lock["files"].items():
            verify_file(path / f, m)
    return dict(
        profile=profile,
        arch=a,
        boards=boards,
        topology_matches=target,
        image=image,
        image_present=have,
        gpu_queried=gpu is not None and gpu.returncode == 0,
        image_queried=inspector is not None,
        missing_files=len(missing),
        checkpoint_verified=not missing,
        forward="NOT_RUN",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=("stage", "preflight"))
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    p.add_argument("--profile", choices=("dual-rtx", "spark"), default="dual-rtx")
    a = p.parse_args()
    if a.operation == "stage":
        stage(Q4, a.directory, a.workers)
    else:
        print(json.dumps(preflight(Q4, a.directory, a.profile), indent=2))
