# Run and recover Office Alpha

## Ten-person synthetic workbench

Use a local Linux host with Python 3.10 or newer and SQLite. The server uses the standard library. Browser users on Windows or Linux need no workstation agent. Use a private directory outside the repository for all runtime state.

```sh
umask 077
R=$(mktemp -d)
python3 -B office_web.py init-demo --data "$R/office" --tokens "$R/demo-tokens.json"
python3 -B office_web.py serve --data "$R/office" --port 8788 --model reference
```

Open `http://127.0.0.1:8788`. Copy Alice's synthetic session token from the operator file into the login box. Do not paste this file into a ticket. Create a document in Atlas, upload a text draft, review it, then publish against the displayed head. Subscribe to that document. Publish a second version and check the linked correction in the inbox. Sign out and use a second account to confirm the document is hidden until a grant exists. Open the access-request screen with a document link. The publisher can approve or decline the request. A direct link never grants read access.

Change the serve option to `--model off` to use publish, review, version comparison, search, access decisions and workspace operations without any model. The reference backend is deterministic. `demo.py --data "$R/old-demo"` preserves the original two-desk fixture. It is a synthetic operator tool. Never expose the legacy desk routes as an employee login.

## Service boundary

Central alone holds the database owner lock. A second service on the same database is rejected. The authenticated API binds loopback, accepts explicit same-origin POSTs, verifies identity at emission and refuses origin or actor overrides. Response chunks are 16 KiB. A byte already reserved or sent cannot be retracted. An unrelated authority event can conservatively cut a large response short. Clients must discard incomplete responses and use their original nonce when checking an uncertain mutation.

The primary Linux service account owns a private 0700 data tree. No encryption-at-rest provider is bundled. Secure the disk and independent backup media, configure OS-level access and encrypted transport separately before real use. Never issue public links to the SQLite file, objects, or token file. History and event records are retained in this Alpha. Workspace values expire and an operator runs `gc` to reclaim them. Tell people to export valuable authorized work or request publication before its expiry. No employee activity ranking or raw HTTP body/credential log is generated. Model outputs, task objectives and formal content are themselves sensitive in the authority database.

Synthetic local sessions expire after eight hours. To rotate one, stop the service and run:
```sh
python3 -B office_web.py rotate --data "$R/office" --actor alice --tokens "$R/new-session.json"
```
Rotation invalidates the old local token. The optional gateway accepts a bearer signed with HMAC-SHA256 over the ASCII base64url payload. Claims are exactly issuer `office-gateway`, audience `galatea-office-alpha`, registered subject, session ID, not-before and expiry at most 300 seconds later. The service verifies all fields on each request. It never trusts a forwarded identity header. An operator must implement and verify the external identity provider, TLS termination, key delivery/rotation, replay and session revocation, and network access policy before any enterprise deployment. Forward a canonical loopback Host and trusted origin after boundary validation. See `office_security.Gateway` and `test_alpha_http`.

## Explicit import and external actions

An operator may inventory one selected regular file in an approved private directory. The manifest binds its name, size and hash. A changed file requires a new inventory. The import creates a private workspace item only.
```sh
python3 -B office_web.py inventory --data "$R/office" --approved-root "$R/import" --name plan > "$R/inventory.json"
python3 -B office_web.py import --data "$R/office" --approved-root "$R/import" --name plan --actor alice --nonce import-001 --manifest "$R/inventory.json"
```
These offline operations require exclusive database ownership. No recursive discovery or untrusted path is accepted. Manual upload and explicit publication remain available when the fake connector is offline. Text/structured extraction is bounded. No shell, PDFs, OCR, scripts, device mounts or network fetching are exposed to workbench tools.

External delivery is disabled by default. `--enable-local-effect-fixture` allows only a private, local synthetic sink. The approved digest covers actor, approved version and attachment, destination, purpose, exact body and expiry. Restricted destinations block. A receipt loss becomes UNKNOWN. The authorized reconciliation operation compares independently stored sink bytes. Missing or different bytes leave UNKNOWN in place and never authorize a resend. Restart converts leftover in-flight sends to UNKNOWN. Real ERP/mail/Drive access remains outside this release.

## Backup, crash and rollback

Stop the serving process cleanly with Ctrl-C for the offline command interface. During application-driven backup the store lock coordinates copying and garbage collection.
```sh
python3 -B office_web.py backup --data "$R/office" --out "$R/backup-01"
python3 -B office_web.py restore --snapshot "$R/backup-01" --data "$R/recovered" --pin "$TRUSTED_MANIFEST_SHA256"
python3 -B office_web.py unfence --snapshot "$CURRENT_APPROVED_BACKUP" --data "$R/recovered" --pin "$CURRENT_APPROVED_SHA256"
```
Obtain the trusted current manifest pin independently. A hash calculated from a damaged or obsolete backup alone establishes no authority. Restore checks all objects and database bytes, then leaves the new directory fenced. Unfence compares the recovered database to a separately designated **current** policy snapshot before permitting service. If the original authority was lost and currency cannot be proved, remain offline for human resolution. There is no automatic promotion of a stale backup.

Version 0 is the original two-desk schema. The migration retains its tasks/facts/mail in their original realm and saves a pre-Alpha SQLite snapshot before the Alpha schema transaction. The authenticated workbench will not execute legacy queued tasks. A rollback uses the untouched pre-upgrade backup with the appropriate previous code, offline and after operator reconciliation. Never downgrade an already migrated live database. GC has a grace period for unreferenced installed objects, takes the store lock and does not remove referenced versions. The RPO is the last independently verified backup and its policy checkpoint. No replication or real organization RTO is claimed.

## Compute and troubleshooting

The service continues to authorize and serve documents independently of compute. A registered dependency can wait for a missing head or fact. A worker that cannot fit mandatory evidence, loses authority, exhausts its budget or gets an incomplete model response cannot publish it as an answer. Review or narrow the objective, make the source available, or file a fresh task. Superseded messages link to the preceding entry and lose their protected body when no longer authorized.

The authenticated native profile requires the locked Qwen3 full-attention checkpoint, a compatible vLLM environment and a matching single GPU. Run `office_web.py serve --data ... --model native --weights ...` inside that environment. Its separate engine process has bounded timeouts and private APC disabled. A failed request is never replayed during owner replacement. Future new requests may start a fresh owner at most twice in a 60-second window. The local HTTP adapter requires a loopback URL, an explicitly selected served model and `--http-synthetic-only`. It cannot attest a third-party server's cache isolation. Never use it with private materials.

The selected enterprise profile and historical single-GPU rerun are documented in [hardware.md](hardware.md). API field definitions and example employee flows are in [api.md](api.md). Use [acceptance.md](acceptance.md) for test commands, evidence and outstanding gates.
