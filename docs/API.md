# Trinity API Reference

Grounded in the live route table (`src/api/routes.py`, mounted under `/api`) and the current implementation.

- **Base URL (local):** `http://127.0.0.1:8000/api`
- **Auth:** shipped `.env.dummy` sets `TRINITY_AUTH_ENABLED=true` (with `TRINITY_ENV=development` and dummy secrets that must be replaced in production; see `src/core/config.py`), so accounts use scrypt-verified credentials, JWT access + rotating refresh tokens (`/api/accounts/*`), and `Authorization: Bearer <token>`. Only when `TRINITY_AUTH_ENABLED=false` (the code-level fallback when `.env.dummy` is absent and the env var is unset) does `/api/login` mint a per-process dev token with relaxed protection.
- **Envelope:** engine/workflow executions return `{success, engine, operation, result, artifacts, validation, errors, job_id}`. Tracked failures return `success:false` (HTTP 200) with errors; unknown ids/resources are real 404s.
- **Limits:** exports/downloads and LLM/agent calls are metered per-day; over-limit returns an honest 402 naming the plan and limit (`src/api/limits.py`).

## Route index (92 routes)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Service health |
| POST | `/login` | Login (dev token or M30 account login) |
| GET | `/engines` | List registered engines/capabilities |
| POST | `/execute` | Run an engine operation |
| GET | `/jobs` | List recent jobs |
| GET | `/jobs/{job_id}` | Get a job |
| GET | `/artifacts` | List stored artifacts |
| GET | `/artifacts/{artifact_id}` | Download an artifact (export/metered) |
| GET | `/projects` | List stored design records |
| POST | `/projects/from-engine-results` | Build/save a design record from engine results |
| GET | `/projects/{record_id}` | Get a design record |
| PUT | `/projects/{record_id}` | Save/replace a design record (validated) |
| GET | `/projects/{record_id}/inspect` | Read-only inspect view of a record |
| GET | `/projects/{record_id}/report` | HTML verified report (checks run fresh) |
| GET | `/projects/{record_id}/snapshots` | List snapshots |
| GET | `/projects/{record_id}/snapshots/compare` | Compare snapshots |
| POST | `/projects/{record_id}/snapshots/{snapshot_id}/restore` | Restore a snapshot |
| GET | `/projects/{record_id}/bom.csv` | BOM CSV export |
| GET | `/projects/{record_id}/bom.xlsx` | BOM XLSX export |
| GET | `/projects/{record_id}/bom-priced.csv` | Priced BOM CSV export |
| POST | `/projects/{record_id}/bom/rebuild` | Rebuild BOM from PCB |
| GET | `/reference` | List reference designs |
| GET | `/match` | Match reference designs by tags (`?tags=`) |
| POST | `/projects/from-reference/{design_id}` | Create a project from a reference design |
| POST | `/reference/promote/{design_id}` | Promote a qualified candidate to a reference design |
| POST | `/reference/corrections/{design_id}` | Append user corrections to a reference design |
| POST | `/reference/candidates/{design_id}` | Add a candidate for a reference design |
| POST | `/firmware/export-zip` | Export a firmware ZIP |
| POST | `/exports/firmware-zip` | Alias for firmware ZIP export |
| POST | `/cad/export-step` | Export a CAD STEP file when the kernel is available |
| POST | `/exports/step` | Alias for CAD STEP export |
| GET | `/parts` | India parts catalog |
| GET | `/fabs` | India fabs catalog |
| GET | `/fabs/search` | Search fabs with capability/distance filters |
| POST | `/uploads` | Upload a file (stored as an artifact) |
| POST | `/uploads/attachments` | Upload a chat attachment (txt/md ingest, PDF/images inspected) |
| POST | `/math/solve` | Math solve convenience endpoint |
| POST | `/cad/generate` | CAD generate convenience endpoint |
| POST | `/cad/families` | CAD parameter families |
| POST | `/cad/nest` | CAD nesting/plate packing |
| POST | `/cad/drawings` | CAD drawings (DXF sheets) |
| GET | `/cad/catalog` | CAD catalog (parts, params, formats) |
| POST | `/requirements/execute` | Single-domain routing + execute |
| POST | `/literature/ingest` | Literature ingest alias for RAG ingest |
| POST | `/rag/ingest` | Ingest documents into the RAG pipeline |
| POST | `/literature/query` | Literature query alias for RAG query |
| POST | `/rag/query` | Query the RAG pipeline |
| POST | `/intelligence/stream-plan` | Stream a plan (SSE) |
| POST | `/agents/{role}/run` | Run an agent loop (role-gated) |
| POST | `/workflows/execute` | Execute a multi-node DAG workflow |
| GET | `/update/check` | Check for an update (never downloads) |
| POST | `/update/apply` | Stage a verified update (explicit confirm) |
| GET | `/trust/about` | Trust: about (DRAFT banner) |
| GET | `/trust/privacy` | Trust: privacy (DRAFT banner) |
| GET | `/trust/terms` | Trust: terms (DRAFT banner) |
| GET | `/trust/ownership` | Trust: design ownership (DRAFT banner) |
| POST | `/feedback` | Submit feedback (local log; optional endpoint) |
| GET | `/explain` | Explain/validate a report's cited checks |
| POST | `/fix` | Legacy fix summary (snapshot + patch suggestions) |
| POST | `/fix/propose/{record_id}` | Propose deterministic patches for a FAILED record |
| POST | `/fix/apply/{record_id}` | Apply a patch (snapshot, re-inspect, before/after) |
| POST | `/fix/restore/{record_id}` | Restore a snapshot |
| POST | `/engines/math` | Typed math engine request |
| POST | `/engines/cad` | Typed CAD engine request |
| POST | `/engines/pcb` | Typed PCB engine request |
| POST | `/engines/firmware` | Typed firmware engine request |
| POST | `/engines/verification` | Typed verification engine request |
| POST | `/engines/crosscheck` | Typed crosscheck engine request |
| POST | `/engines/research` | Typed research engine request |
| POST | `/engines/robotics` | Typed robotics engine request |
| POST | `/engines/simulation` | Typed simulation engine request |
| POST | `/engines/vision` | Typed vision engine request |
| POST | `/engines/literature` | Typed literature engine request |
| POST | `/engines/{engine}` | Fallback dispatch for any other registered engine |
| POST | `/run` | Rule-based /run orchestration (router -> plan -> engines) |
| GET | `/templates` | List available design templates |
| POST | `/templates/{template_id}/generate` | Generate a design from a template |
| POST | `/accounts/signup` | Create an M30 account |
| POST | `/accounts/verify` | Verify an account email token |
| POST | `/accounts/refresh` | Rotate a refresh token for a new access pair |
| POST | `/accounts/reset-request` | Request a password-reset token |
| POST | `/accounts/reset-confirm` | Confirm a password reset |
| POST | `/accounts/logout` | Revoke the current refresh token |
| GET | `/accounts/me` | Current account profile |
| DELETE | `/accounts/me` | Delete the current account |
| GET | `/billing/plans` | List billing plans and prices |
| POST | `/billing/checkout` | Start a Razorpay checkout for a plan |
| POST | `/billing/webhook` | Razorpay webhook receiver (signature-verified) |
| GET | `/billing/subscription` | Current user's subscription state |
| POST | `/billing/cancel` | Cancel the current subscription |
| GET | `/billing/plan-token` | Signed offline plan token for the current subscription |
| GET | `/trust` | Trust index: company, support email, policy version and all policies |

## Core concepts

### Design record
A design record is the verbatim-IR JSON object stored per project (`src/engines/crosscheck/record.py`) with sections like `pcb`, `firmware`, `holes`, `connectors`, `enclosure`, `bom`, `power`, `engine_checks`. Validation uses `DesignRecord.from_dict` (the same loader the API uses) so a record that cannot be loaded cannot be saved.

### Cross-checks and report
`assemble_report(record)` runs deterministic checks (C00 gate + C01-C11) fresh and folds overall status: `VERIFIED` only when every check passes (WARN never grants VERIFIED). The HTML report is generated on request (`GET /projects/{id}/report`), never stored.

### Fix mode (deterministic, reversible)
Fix mode proposes rule-based patches for implemented check ids (C02, C03, C04, C08, C09, C10, C11). Patches are recomputed from the live record, validated, and refused if stale. Apply snapshots first, saves the patched record, re-runs the report, and returns before/after + a `made_worse` flag + a restore pointer. Max 3 attempts (counted from `fix:attempt-N` snapshots). Unfixable checks remain hints. A model may never set a verdict.

## Key endpoint details

- **Projects:** `GET /projects` lists records (unreadable ones show their error, not hidden). `PUT /projects/{record_id}` validates and saves. `GET /projects/{record_id}/inspect` is read-only. `GET /projects/{record_id}/report` renders the fresh HTML report.
- **Snapshots:** list/compare/restore under `/projects/{record_id}/snapshots*` (restore snapshots current state first).
- **BOM:** `/bom.csv`, `/bom.xlsx` (BOM + meta sheet, no formulas), `/bom-priced.csv` (Convention 9: `bom_value`, `bom_package`, `source`, `price_note`; stale >90 days labeled), `/bom/rebuild` rebuilds from PCB.
- **Reference/parts/fabs:** `/reference`, `/match?tags=`, `/projects/from-reference/{design_id}`, `/reference/candidates/{design_id}`, `/parts`, `/fabs`, `/fabs/search` (capability/distance filters).
- **Templates:** `GET /templates` lists design templates; `POST /templates/{template_id}/generate` generates a design from one.
- **Accounts:** `/accounts/signup|verify|refresh|reset-request|reset-confirm|logout` and `GET|DELETE /accounts/me` (M30; JWT access + rotating refresh, see Auth above).
- **Billing:** `GET /billing/plans`, `POST /billing/checkout`, `POST /billing/webhook` (signature-verified), `GET /billing/subscription`, `POST /billing/cancel`, `GET /billing/plan-token` (offline-grant token).
- **Execution:** `/execute` (engine op), `/math/solve`, `/cad/generate|families|nest|drawings`, `/cad/catalog`, `/requirements/execute` (single-domain), `/workflows/execute` (DAG; failed deps block dependents as `queued`; `{node:<id>}.result.<path>` threads results), `/intelligence/stream-plan` (SSE; final frame is a validated executable plan or an honest refusal/fallback), `/agents/{role}/run`.
- **Artifacts/uploads:** `POST /uploads` stores a file as an artifact; `GET /artifacts/{artifact_id}` downloads (metered).
- **Update:** `/update/check` never downloads; `/update/apply` requires `{confirm:true}` and stages a hash/layout-verified update for next boot.
- **Trust/feedback:** `/trust/about|privacy|terms|ownership` return DRAFT-bannered copy from config; `/feedback` logs (and optionally POSTs to `TRINITY_FEEDBACK_ENDPOINT`).
- **Explain/Fix:** `GET /explain?record_id=` validates cited check ids. `POST /fix/propose/{record_id}` proposes patches (no snapshot). `POST /fix/apply/{record_id}` body=a patch snapshots+applies+saves+re-inspects and returns before/after/diff/`made_worse`/restore pointer (400 stale/invalid, 409 after 3 attempts). `POST /fix/restore/{record_id}?snapshot_id=` restores a snapshot. `POST /fix?record_id=&attempts=` is the legacy summary flow.

## Errors & honesty rules

- Unknown record/job/artifact/snapshot -> 404. Invalid record/patch/plan/params -> 400/422 with a reason.
- Tracked engine failures -> 200 with `success:false` and `errors[]` (never a fake pass).
- Unavailable capabilities (no native binary/kernel/model/toolchain) -> explicit `capability_unavailable`/SKIP-style reason, never fabricated output.
- Verdicts are computed by deterministic checks; models may propose text/edits/plans but never set pass/fail or VERIFIED.
