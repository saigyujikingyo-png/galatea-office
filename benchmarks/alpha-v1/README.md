# Office synthetic Alpha evidence

The CPU workload and acceptance criteria were registered at `7e192cd`. The measured workload, browser and tokenizer sources correspond to `66ebb97502e38b8350615177d5de14a25b9c3378`. The recovery fixture and offline maintenance update are in `68d05d3`. Original historical GPU results one directory above are unchanged.

* [Clean checkout](clean-checkout.json) records 65 passing Python tests, the two-desk demo, 12 real browser steps, recovery and selected-checkpoint CPU tokenizer re-execution from `c6e5f4a`.
* `cpu.json` contains 640 sampled client operations. Row timings are local monotonic durations. The static and reactive arms share current business inputs and use the same deterministic answer transform.
* `browser.json`, `desktop.png` and `mobile.png` are observed loopback Chromium results for synthetic employees.
* `tokenizer.json` used the actual Qwen3 tokenizer. It ran no forward. `qwen3-weight-check.json` independently verified all locked files, the packed tensor layout and scales.
* [Single-card Qwen3 GPU replay](qwen3-gpu/README.md) includes actual HTTP outputs, all first-position arrays, physical pages, private concurrency, paired latency and a kernel-event export. Separate [original CPU concurrency](legacy-concurrency.json) passed 42/42 tasks across nine schedules.
* [Actual Qwen4 tensor layout](qwen4-layout.json) reconciles all 11 digest-verified shards with the original index; the [machine preflight](qwen4-preflight.json) records the local single board, 0 missing files and no target forward.
* `qwen4-tokenizer.json` contains six actual single-language Office encodings using the selected checkpoint. The native class and the pinned compatibility tokenizer returned the same IDs in every pair. Exact ordered roles include the vendor's additional system turn. No model was loaded. The original generic auto-load and first role-count fixture limitations are described in [the runbook](../../docs/alpha/hardware.md).
* `recovery.json` is a timed local recovery drill, including rejection of an earlier permissive backup.

```sh
python3 -B tools/check_alpha_evidence.py benchmarks/alpha-v1
```

All personnel names, documents, dates and outputs in these fixtures are synthetic. OS/GPU identifiers, bearer tokens and raw private coordination materials are excluded. The hardware outcome is reported separately in the acceptance matrix.
