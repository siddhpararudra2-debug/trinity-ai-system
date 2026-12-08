# Trinity API Reference

Grounded in the live route table (`src/api/routes.py`, mounted under `/api`) and the current implementation.

- **Base URL (local):** `http://127.0.0.1:8000/api`
- **Auth:** when `TRINITY_AUTH_ENABLED=false` (dev default), `/api/login` returns a per-process dev token and protected behavior is relaxed. When enabled, accounts use JWT access + rotating refresh tokens (`/api/accounts/*`) and `Authorization: Bearer <token>`.
- **Envelope:** engine/workflow executions return `{success, engine, operation, result, artifacts, validation, errors, job_id}`. Tracked failures return `success:false` (HTTP 200) with errors; unknown ids/resources are real 404s.
- **Limits:** exports/downloads and LLM/agent calls are metered per-day; over-limit returns an honest 402 naming the plan and limit (`src/api/limits.py`).

## Route index (48 routes)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Service health |
| POST | `/login` | Login (dev token or M30 account login) |
| GET | `/engines` | List registered engines/capabilities |
| POST | `/execute` | Run an engine operation |
| GET | `/jobs` | List recent jobs |
| GET | `/jobs/{job_id}` | Get a job |
| GET | `/artifacts/{artifact_id}` | Download an artifact (export/metered) |
| GET | `/projects` | List stored design records |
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
| POST | `/reference/candidates/{design_id}` | Add a candidate for a reference design |
| GET | `/parts` | India parts catalog |
| GET | `/fabs` | India fabs catalog |
| POST | `/uploads` | Upload a file (stored as an artifact) |
| POST | `/math/solve` | Math solve convenience endpoint |
| POST | `/cad/generate` | CAD generate convenience endpoint |
| POST | `/cad/families` | CAD parameter families |
| POST | `/cad/nest` | CAD nesting/plate packing |
| POST | `/cad/drawings` | CAD drawings (DXF sheets) |
| GET | `/cad/catalog` | CAD catalog (parts, params, formats) |
| POST | `/requirements/execute` | Single-domain routing + execute |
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
- **Reference/parts/fabs:** `/reference`, `/match?tags=`, `/projects/from-reference/{design_id}`, `/reference/candidates/{design_id}`, `/parts`, `/fabs`.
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
