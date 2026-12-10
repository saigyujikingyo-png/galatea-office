# Hardware qualification

## Locked Qwen3 regression

[model-lock.json](../../model-lock.json) pins fourteen files and the official linux/amd64 vLLM 0.18.0 image. The historical data in `benchmarks/blackwell.json` and `benchmarks/engine-snapshots.json` remains unchanged. Historical single-card evidence cannot establish business outcomes, stable tail latency, a dual-card deployment or performance of a different model.

```sh
python3 -B blackwell.py fetch "$MODEL"
python3 -B blackwell.py check "$MODEL"
IMAGE=$(python3 -c 'import json; print(json.load(open("model-lock.json"))["vllm_image"])')
docker pull --platform linux/amd64 "$IMAGE"
bash tools/alpha_gpu.sh "$MODEL" "$NEW_RESULT_DIR"
```

The script uses one RTX PRO 4000, a locked read-only checkpoint and source tree, six CPU cores, private IPC and no external container network. It records the board, separate exit status per suite, first-position arrays, native page counts, comparative latency and per-request private results. The HTTP regression runs the server and clients on loopback inside the same container. The private profile has APC and physical leases disabled and exercises 1/2/4/8 submitted jobs through a single supervised child. Its exact-date gate, observed first text and completed response are distinct from per-kernel measurements.

If a locked dependency is missing, preserve the original failure before changing the runner. A source-only or tokenizer-only result is not a model forward. Do not substitute a different wheel or checkpoint under the original result.

## Selected enterprise target

The business deployment is **two RTX PRO 4000 Blackwell boards and Qwen4-35B-A3B NVFP4**. The current host has one such card. A pair of independent Spark/GB10 systems each has one GPU and unified memory. Neither environment qualifies the dual discrete-card deployment. License, public checkpoint filenames, model revision, byte counts, per-file hashes and architecture-specific container digests are pinned [here](../../hardware/qwen4-nvfp4.lock.json). The checkpoint is 46,920,530,524 bytes including files in the lock. Peak per-device allocations and reserved KV memory must be measured.

```sh
python3 -B office_hardware.py stage --directory "$QWEN4"
python3 -B office_hardware.py preflight --directory "$QWEN4" --profile dual-rtx
# On a separately booked GB10, use --profile spark.
```

[The published checkpoint](https://huggingface.co/RadixArk/Qwen4-35B-A3B-NVFP4/tree/b5e5f103d0413640b83981af5b9cb932fd0e6d53) and [the SGLang recipe](https://docs.sglang.io/cookbook/autoregressive/Qwen/Qwen4-35B-A3B) are the starting point. Preflight merely reads local software, hardware and the staged files. It never starts a model. The authorized Spark smoke uses a single GB10, TP=1, short synthetic inputs, no MTP and the ARM image digest. The enterprise TP=2 profile needs actual PCIe/P2P/NCCL topology, host offload, peak memory, concurrency and numerical measurements. A shared memory budget is insufficient evidence for two discrete cards.

Do not carry the single-card vLLM native page manager into QSA/GDN or speculative mode. Approved tests use no real company data, external transactions or telemetry. Remote tokenizer code, if required by a backend, must come from the immutable reviewed checkpoint in an offline container. Keep each hardware result with its actual platform and model.
