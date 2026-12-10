#!/usr/bin/env bash
# Run once on one allocated Spark inside the existing operator's resource window.
# This launcher does not reserve a machine, transfer data or pull an image.
set -eu
src=$(cd "$(dirname "$0")/.." && pwd)
model=$(realpath "${1:?approved pinned model directory}")
out=$(realpath -m "${2:?new operator evidence directory}")
test ! -e "$out"
case "$(uname -m)" in aarch64|arm64) ;; *) echo "Expected a single GB10 on ARM" >&2; exit 3;; esac
image=$(python3 -c 'import sys,json;l=json.load(open(sys.argv[1]));print(l["container_repo"]+"@"+l["images"]["arm64"])' "$src/hardware/qwen4-nvfp4.lock.json")
docker image inspect "$image" >/dev/null
if nvidia-smi --query-compute-apps=pid --format=csv,noheader | grep -Eq '^[0-9]'; then echo "GPU already in use" >&2; exit 3; fi
umask 077
mkdir "$out" "$out/cache" "$out/cache/home"
nvidia-smi --query-gpu=name,compute_cap,driver_version --format=csv > "$out/board.csv"
test "$(grep -c 'GB10.*12.1' "$out/board.csv")" = 1
printf '%s\n' "$image" > "$out/image.txt"
set +e
docker run --rm --network none --gpus device=0 --shm-size=2g --cpus=6 \
  --user "$(id -u):$(id -g)" -e USER=office -e LOGNAME=office -e HOME=/cache/home -e TORCHINDUCTOR_CACHE_DIR=/cache/inductor -e HF_HUB_OFFLINE=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
  -e DO_NOT_TRACK=1 -e XDG_CACHE_HOME=/cache -e PYTHONDONTWRITEBYTECODE=1 -e TOKENIZERS_PARALLELISM=false \
  -v "$src:/work:ro" -v "$model:/model:ro" -v "$out:/evidence" -v "$out/cache:/cache" \
  -w /work --entrypoint python3 "$image" -B qa_spark_qwen4.py --model /model --out /evidence/run > "$out/launcher.log" 2>&1
status=$?
set -e
printf '%d\n' "$status" > "$out/exit.txt"
exit "$status"
