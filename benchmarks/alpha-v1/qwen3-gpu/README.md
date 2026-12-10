# Qwen3 single-card Alpha replay

This directory records actual inference on one RTX PRO 4000 Blackwell, SM120, driver 595.99.02. [Source and digests](manifest.json) bind implementation `393a050`, Qwen3-8B-NVFP4 revision `ccd10a893cbca613259517c3efe08e151ddf2b8e` and vLLM 0.18.0. Docker enforced private networking and a host-user UID. The first run stopped before model execution during compiler-cache initialization. Its original suite exit codes and the repair are in the manifest. All five subsequent suite/check processes exited zero.

| Measurement | Baseline | Office | Scope |
| --- | --- | --- | --- |
| Prefill rows for revised 408-token prompt under cache pressure | 408 | 88 | Four pressure pairs. Two hot pairs both computed 88 rows |
| First text after revision with pressure, median | 28.930 ms | 22.228 ms | Eight paired trials. All eight favored Office |
| Whole scenario with pressure, median | 775.802 ms | 782.001 ms | Office was faster on four of eight pairs |
| Whole hot scenario, median | 279.294 ms | 278.884 ms | Eight pairs with a hot cache |
| First-wave requests / common physical pages | 2 / 23 | 2 / 23 | Each scheduler admitted both on the first forward |
| Final current answers on the historical HTTP comparison | 6/12 | 12/12 | Static answers stayed frozen on purpose. Central reran six affected tasks and zero unrelated tasks |

The ordinary warm-cache run and the Office warm run returned identical full FP32 first-position distributions for all four edit types (151,936 entries each). Comparing cold to warm yielded nonzero total variation on some edits, up to 0.006503. Greedy outputs matched under the two timing conditions. The separate private production-shaped profile disabled prefix caching and Office snapshot leases. Its 15 synthetic orders at submitted loads 1/2/4/8 all returned their registered dates.

The [timing rows](timing/) and [quantiles](latency-quantiles.json) include raw prompt/cached/emitted tokens, elapsed time to first token, completed answer and total scenario. Post-first time per emitted token divides the host's observed interval after the first token by the remaining emitted token count. It is an application-side measure. Each arm has eight observations per cache condition, so p95/p99 are the observed maximum and say little about tail capacity. No board power or aggregate enterprise speedup was measured.

## Original probes on fresh servers

The [dedicated six-request cache check](legacy/prefix/result.json) again reported 448 of 526 cached tokens across employees on the same order and 64 of 526 across orders. All six generated the expected quantity. A separate [one-request GPU profile](legacy/kernels/result.json) captured 2,348 positive-duration GPU kernel events, including 576 with explicit FP4 GEMM symbols. Its [compact event export](legacy/kernels/events.json.gz) keeps every GPU kernel symbol and duration. Original trace file hashes are in the result. Host trace records, databases and process logs are excluded. Both server processes shut down cleanly.

Run `python tools/check_alpha_gpu.py benchmarks/alpha-v1/qwen3-gpu` in an environment with NumPy. It recalculates page accounting, reads the archived full-vocabulary arrays, checks application receipts and recomputes latency from the individual pairs. [Hardware reproduction procedure](../../../docs/alpha/hardware.md). This is a single-GPU Qwen3 regression. Enterprise Qwen4 and the dual-card deployment have separate acceptance gates.
