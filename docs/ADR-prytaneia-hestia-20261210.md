# ADR — Prytaneia and Hestia: independent project identity

Date: 2026-12-10. Status: OWNER_APPROVED_NAMING / MIGRATION_PENDING / DOCUMENTATION_ONLY.

## Decision

The project owner has approved the following names for the former Galatea Office project:

- **Prytaneia** — the complete shared cognitive infrastructure system, including the organizational data authority, document versions, governance, workspaces, deterministic tools, task orchestration and replaceable compute runtime.
- **Hestia** (Ἑστία) — the persistent, logically unified organizational agent within Prytaneia. One shared cognitive service for all authorized participants, not one independent personal secretary per employee or a private assistant belonging to management.
- **Galatea** — the independent research project on embodied, persistent artificial cognition, neural state, memory, perception and learning. Retains its existing name and research scope. Prytaneia arose as a project-level technical spillover from Galatea, not a commercial version or renaming of Galatea itself.

Descriptor: **Shared Cognitive Infrastructure**.
Motto: **One hearth. Many minds.**
Chinese: 一处共同的炉火，许多独立的思想。

The names evoke Hestia and the common civic hearth of the ancient Greek prytaneion. Prytaneia is the project name; Hestia is the agent identity, not a claim about consciousness or sentience.

## Architectural meaning

One logical organizational cognition does not imply one physical process, model, GPU or unfiltered shared prompt. It means coherent authorized facts, versioned documents, durable tasks, dependencies, permissions, receipts and correction semantics. Personal workspaces and professional judgments remain separate. Workers and models are replaceable execution mechanisms under one logical authority.

Hestia serves managers and employees under the same organizational constitution. Management requests, AI-created tasks and resource use are all subject to deterministic authorization, feasibility, capacity, provenance and transaction constraints. Hestia can flag conflicts, propose alternatives, defer or decline unauthorized work; it cannot unilaterally change the constitution, grant itself powers, assume legal authority or override human professional responsibility. A model's assertion does not publish a fact or prove an action occurred.

No mandatory agent use, employee activity surveillance, token-based individual rankings, private desktop ingestion or unrestricted access. Manual authorized workflows remain available without inference. Optimize accepted business outcomes and total human/compute/coordination cost rather than AI usage. Preserve human appeal, review and accountable approval.

## Naming vocabulary

| Term | Meaning |
| --- | --- |
| Prytaneia | Entire independent infrastructure project |
| Hestia | Persistent shared organizational agent |
| Prytaneia Git | Working name for authoritative file/version subsystem |
| Prytaneia Runtime | Working name for cognitive/compute runtime |
| Prytaneia Workspace | Working name for employee-facing workspace |
| Prytaneia Constitution | Working name for common governance contract |

The two primary names are approved. Subsystem labels are descriptive working vocabulary; no module/API rename is mandated here.

## Migration sequencing

1. Record this ADR as an independent documentation change. Preserve the reviewed Alpha branch and all existing benchmarks, historical names, commits, PR links, license and attribution.
2. After the integrated implementation [PR #4](https://github.com/saigyujikingyo-png/galatea-office/pull/4) is independently reviewed, coordinate a dedicated branding migration on the accepted base. Update public README, UI labels, architectural documentation and citation metadata. Keep “formerly Galatea Office” for historical discoverability.
3. Inventory repository slug, package/import names, CLI, configuration, database/schema, protocol/identity claims, cache namespaces, artifact paths and automation before changing them. Do not silently change persisted identity, authorization, model/weight locks, receipts or compatibility. Prefer aliases or explicit versioned migration with tests; keep historical evidence byte-identical.
4. Repository rename, public domain, distribution namespace, trademark clearance and publication are separate owner decisions. No availability or legal clearance is claimed. Hestia's public identity is not an authorization to deploy an autonomous persistent process or connect real company data.

## Relationship to Alpha

The approved nomenclature does not change the acceptance contract of the original [Alpha mandate](https://github.com/saigyujikingyo-png/galatea-office/blob/plan/alpha-integrated-implementation-20261210/docs/alpha-integrated-implementation-20261210.md), [native snapshots #1](https://github.com/saigyujikingyo-png/galatea-office/pull/1), [technology watch #2](https://github.com/saigyujikingyo-png/galatea-office/pull/2), or [control plane #3](https://github.com/saigyujikingyo-png/galatea-office/pull/3). At naming intake, #4 was draft at `2c267aabbd84ba039fc102a3836fa24ba76a1924`. Its synthetic CPU and single-card Qwen3 evidence do not establish production acceptance, full Hestia persistent cognitive behavior, safe cross-user cache reuse or dual-card Qwen4 inference.

This ADR changes documentation only. No runtime implementation, tests, model download, external actions, repository rename or merge is performed by it.
