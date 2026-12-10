# Alpha acceptance matrix

On a clean export of `c6e5f4a`, all **65 unit and integration tests passed**. The original two-desk demo, browser workflow, policy-fenced restore and six selected-model tokenizer pairs ran again from that export. [Clean-checkout results](../../benchmarks/alpha-v1/clean-checkout.json) identify the source, environment and checks. Each row below specifies its own evidence and scope. Independent review is still required before release.

| Gate | Result | Implementation and evidence |
| --- | --- | --- |
| A0. Baseline and source review | PASS | Original 20-test main and 31-test integration. [All twelve #1 findings](review.md), [preregistered experiment](contract.md), source ancestry and separate original data in `benchmarks/` |
| A1. File/policy authority | PASS on local Linux | `office_files`, `office_storage`, `office_schema`. Tests cover simultaneous CAS, explicit review, restore as a new version, duplicate and conflicting nonce, expiry, group changes, migration, file integrity, subprocess stops and fenced backup. [Measured restore](../../benchmarks/alpha-v1/recovery.json) |
| A2. Persistent work | PASS on fixtures | `Office.watch/_refresh/_finish_doc/messages` and the original Central tables. Expected, missing and exact formal versions, topic fanout, draft isolation, stale generator, missed wake-up, closing and corrections. Task-bound private bytes and a slow HTTP download lose access on revoke in `test_alpha_boundaries` |
| A3. Compute control | PASS for tested CPU/process boundaries | `FairQueue`, `ProcessEngine`, `SupervisedResident`. Subprocess stalls, deadline, simulated memory failure, callback isolation, new-request restart, token budget and TTFT boundaries have dedicated tests. 15 data rows passed the [actual locked tokenizer](../../benchmarks/alpha-v1/tokenizer.json). The current private profile disables APC. Hardware findings have their own row |
| A4. Employee workbench | PASS on Linux server and Chromium | Authenticated HTTP for 10 fixture identities, two projects, manual publish with model off, tied publication, access request/decision, search, history, workspace and short-lived gateway claims. [Real browser](../../benchmarks/alpha-v1/browser.json) exercised Alice and a second principal at 1280×860 and 390×844. Native Windows deployment, enterprise SSO and assistive-technology certification are NOT_RUN |
| A5. Tools and effects | PASS on local fixtures | `Tools.tool_batch/sync/propose/approve/deliver/reconcile_effect`. Inputs, scope, checks after source changes, decimal budget and object bounds. Destination receipt loss, duplicated send, changed payload, policy expiry and post-acceptance revocation are tested. A real external transaction is outside this authorization |
| A6. Reference workload and recovery | PASS on the registered CPU envelope | [640 client-operation samples](../../benchmarks/alpha-v1/cpu.json), actual browser report, recovery and clean-checkout regression. Per-client delays are distinct from inference token timing. No measured whole-company saving |
| Single-card Qwen3 regression | PASS on the pinned RTX PRO 4000 | [Actual GPU rows, arrays, traces and independent checker](../../benchmarks/alpha-v1/qwen3-gpu/README.md). Six physical pairs, four full-vocabulary comparisons, 15/15 private answers, six paired HTTP cases, 16 timing pairs and the historical prefix/kernel probes passed. The pressured revised request was faster in 8/8 pairs. Whole-scenario time did not improve consistently |
| A7. Qwen4 on Spark | NOT_RUN for inference | One-GB10 smoke launcher, offline reviewed text path and pinned ARM image are supplied. No active Office allocation or model forward on GB10 was observed by the time of this report |
| A7. Qwen4 / selected enterprise board pair | NOT_RUN on two RTX boards | [Pinned checkpoint and image](../../hardware/qwen4-nvfp4.lock.json). All 35 checkpoint files verified on the local single RTX host. An independent pass reconciled 11 shards and 124,267 tensor entries. The actual native and compatibility tokenizers produced equal token IDs for 6/6 Office inputs. A GB10 allocation covers a different machine class. Do not count model staging, remote board inventory or a synthetic API mock as a forward |
| Production release | NOT_RUN | No production traffic, external writes or company materials. Independent review, identity gateway, key storage, operational recovery and target capacity qualification are outstanding |

## Reproduce

Run these from the submitted checkout in a private, newly created runtime directory. The integration tests exercise isolated subprocesses and local loopback. The main service has no third-party Python requirement.

```sh
R=$(mktemp -d)
mkdir -m 700 "$R/tmp"
export TMPDIR="$R/tmp" TMP="$R/tmp" TEMP="$R/tmp" PYTHONDONTWRITEBYTECODE=1
python3 -B -m unittest discover -v
python3 -B bench_alpha.py --out "$R/cpu.json"
python3 -B qa_recovery.py --out "$R/restore.json"
python3 -B demo.py --data "$R/two-desk"
```

For browser reproduction use a dedicated Python environment with Playwright 1.56.0 and its Chromium 141 build. Run `python qa_browser.py --out "$R/browser"`. For the real Qwen3 tokenizer checks use Transformers 4.57.6, tokenizers 0.22.1 and Jinja2 3.1.6, then run `python qa_tokenizer.py --tokenizer "$MODEL" --out "$R/tokenizer.json"`. UI screenshots and raw timings will vary. The expected access results, document values and count of affected tasks should not.

## Interpreting the CPU experiment

Each concurrency level independently replays seed 7401 with 40 tasks, 10 users and two projects. Both arms see exactly the same current formal document before final scoring. A static consumer explicitly refreshes all 40. Central regenerates only ten affected tasks, recording no unrelated rerun. Both arms have 40 correct final answers at each level. The fixture rejected ten deliberately unauthorized reads and observed one local destination effect across two submissions at each level. This is a count of eliminated work in this workload. The model call count is zero for both arms.

The raw rows distinguish queue and service time and include answer hashes. Final reactive response p95 was 4.400, 24.485, 4.771 and 25.649 ms at 1/2/4/8 clients (40 final observations per cell). The test does not establish monotonic scaling, savings per employee, or a latency SLA. Cold-start and queuing regimes differ; full recorded p50/p95/p99 are in the data. GPU kernel energy, real-world network traffic and human review time were not instrumented.

The measured single-object recovery drill used 131,072 bytes. Backup took 3.37 ms and restore through re-open and verification took 30.17 ms in this run. A revoked reader remained denied and the older authority snapshot remained fenced. No general RTO or physical-disaster recovery guarantee follows from one local run.

## Limits and review checklist

* One host owns the SQLite ledger and the local object store. External administration, backups, TLS and restore approval are trusted boundaries.
* Alpha work items follow one formal document and up to eight approved fact topics. A revision may cancel or coalesce obsolete work. Arbitrary cross-document workflow programming and a managed enterprise directory are not provided.
* Workbench search and content extraction use bounded local resources. Office does not index private desktops, process executable uploads or inherit arbitrary connector credentials.
* Check error and incomplete output separately. A successful file operation proves no model quality property. A real GPU model result proves no legal grant or approved external operation.
* Before release, independently inspect the permission predicates, migration and restore fence, derived workspace handling, native prompt admission, disclosure cutoffs, subprocess lifecycle, and data/telemetry paths. Never import an unrelated system's research data to complete a gate.
