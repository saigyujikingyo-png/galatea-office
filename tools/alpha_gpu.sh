#!/usr/bin/env bash
# Single local SM120 qualification. Use a fresh result directory outside the checkout.
set -eu
model=$(realpath "${1:?model directory}")
out=$(realpath -m "${2:?new output directory}")
src=$(cd "$(dirname "$0")/.." && pwd)
case "${3:-all}" in all|--legacy-probes) ;; *) echo "Expected all or --legacy-probes" >&2; exit 2;; esac
image=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["vllm_image"])' "$src/model-lock.json")
docker image inspect "$image" >/dev/null
python3 -B "$src/blackwell.py" check "$model" >/dev/null
test ! -e "$out"; mkdir -m 700 "$out"
nvidia-smi -i 0 --query-gpu=name,driver_version,compute_cap,memory.total,memory.free --format=csv > "$out/board.csv"
if nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader | grep -Eq '^[0-9]'; then echo "Other GPU compute active" >&2; exit 3; fi
python3 -c 'import sys; l=open(sys.argv[1]).readlines()[1].split(","); assert "RTX PRO 4000" in l[0] and l[2].strip()=="12.0" and int(l[-1].split()[0])>15500' "$out/board.csv"
printf 'suite\texit\n' > "$out/status.tsv"
run() {
  suite=$1; shift
  mkdir -p -m 700 "$out/cache"
  set +e
  timeout --kill-after=40s 30m docker run --rm --gpus device=0 --network none --shm-size=2g --cpus=6 \
    --user "$(id -u):$(id -g)" -e USER=office -e LOGNAME=office -e HOME=/tmp -e TORCHINDUCTOR_CACHE_DIR=/cache/inductor -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e DO_NOT_TRACK=1 \
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/work -e XDG_CACHE_HOME=/cache -e CUDA_CACHE_PATH=/cache/cuda \
    -v "$model:/model:ro" -v "$src:/work:ro" -v "$out:/evidence" -v "$out/cache:/cache" \
    -w /work --entrypoint python3 "$image" -B "$@" > "$out/$suite.log" 2>&1
  rc=$?
  set -e
  printf '%s\t%d\n' "$suite" "$rc" >> "$out/status.tsv"
}
if test "${3:-all}" = --legacy-probes; then
  run prefix qa_locked_service.py --model /model --out /evidence/prefix --task prefix
  run kernels qa_locked_service.py --model /model --out /evidence/kernels --task kernels
else
run controls verify_engine.py --model /model --out /evidence/controls
run private qa_private_gpu.py --model /model --out /evidence/private
run paired qa_locked_service.py --model /model --out /evidence/http
run timing verify_engine_latency.py --model /model --out /evidence/timing
if test -f "$out/controls/result.json" && test -f "$out/timing/result.json"; then
  run summary tools/summarize_engine.py --controls /evidence/controls --timing /evidence/timing --out /evidence/summary.json
fi
fi
awk -F '\t' 'NR>1 && $2!=0 {fail=1} END {exit fail}' "$out/status.tsv"
