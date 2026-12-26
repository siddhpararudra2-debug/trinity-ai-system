# Trinity AI - Architecture

## Overview

Trinity is a local-first, deterministic hardware-design system. The core rule is **verify before advertise**: engines produce structured results, deterministic cross-checks grade them, and anything unverifiable is refused with a stated reason (never a fake pass).

```
[UI / API clients]
        |
        v
  FastAPI (src/api)  -- auth/limits/billing/trust --> SQLite (WAL) + JSON storage
        |
        +--> JobManager (src/jobs) ----> Engine Registry (src/engines/registry)
        |                                      |
        |                    +-----------------+------------------+
        |                    |  native bridge (Trinity.exe --exec/--daemon)
        |                    |  Python engines + real fallbacks
        |                    v
        |             EngineResult (result + artifacts + validation + errors)
        |
        +--> Crosscheck (record/check/report/fix) --> snapshots + HTML report
        +--> RAG/embeddings (src/rag, src/embeddings)  [optional local model; hash/keyword fallback]
        +--> Exports (BOM CSV/XLSX/priced, CAD/PCB artifacts)
```

## Layers

- **API (`src/api/`)**: FastAPI routes (`routes.py`), JWT accounts (`accounts.py`), per-day plan limits (`limits.py`), billing/webhooks (`billing.py`), trust pages (`trust.py`). The route table is pinned by `tests/test_route_table.py`.
- **Jobs (`src/jobs/`)**: `JobManager` runs engine calls, captures status/errors, and persists job records.
- **Engines (`src/engines/`)**: registry + engines `math`, `cad`, `pcb`, `firmware`, `verification`, `vision`, `research`, `simulation`, `robotics`, `crosscheck`. Each returns the envelope `{success, engine, operation, result, artifacts, validation, errors, job_id}`.
- **Crosscheck (`src/engines/crosscheck/`)**: design `record` (verbatim IR), deterministic `check` rules (C00 gate + C01-C11), `report` assembly/HTML render, `snapshots`, and `fix` (rule-based patches).
- **RAG (`src/rag/`, `src/embeddings/`)**: offline retrieval over ingested chunks with explicit embedding mode labeling and a "not found" threshold.
- **Storage (`data/`, `src/core/storage.py`)**: SQLite in WAL mode for jobs/accounts/billing state; design records/snapshots/artifacts on disk under `TRINITY_STORAGE_ROOT` (default `data/`). `DATA_SCHEMA.json` tracks the data schema/migration seam.
- **Config (`src/core/config.py`)**: single env-driven config (`.env.dummy` is the template; real env vars win). Production refuses wildcard/empty CORS.

## Engine model and the native bridge

- **Python is the API/orchestration owner; engines are deterministic.** `math` (SymPy) and `cad` (pure-Python mesh + STL/GLB; STEP via optional kernel) run locally. `pcb`, `firmware`, `simulation`, `robotics`, `vision`, and `research` have real Python fallbacks (honest, no "scaffolded" label): pcb places/routes/design-checks; firmware validates pins/peripherals against an MCU DB and reports `COMPILED` only when a real toolchain ran, else `"static check only, not compiled"`; simulation/robotics/vision/research run their advertised ops within stated limits.
- **Native bridge (preferred when present).** `src/engines/native_bridge.py` drives `Trinity.exe` (C++/Qt app in `app/native/`) via one JSON request on stdin / one envelope on stdout (`--exec`), with a persistent `--daemon` mode. It maps a bounded set of ops per engine; unmapped ops are not advertised (they 501 rather than lie). The bridge isolates native state in a temp storage root and copies artifacts out, so the native process never writes the API DB.
- **Capability honesty.** Unavailable kernels/binaries/toolchains/models yield explicit `capability_unavailable` / SKIP reasons. Tracked failures are `success:false` (HTTP 200); unknown engine/job/artifact is a real 404.

## Design record, cross-checks, report, fix

- **Record (`record.py`)**: a verbatim, sectioned IR (`pcb/firmware/holes/connectors/enclosure/bom/power/engine_checks`). `DesignRecord.from_dict` validates shape; the same validator is used on save and on fix-apply, so an invalid record cannot be persisted.
- **Checks (`check.py`)**: deterministic C00 gate + C01-C11. `run_checks` produces per-check status/reason/location; `overall_status` folds them (any FAIL => FAILED; WARN means not VERIFIED).
- **Report (`report.py`)**: `assemble_report` computes checks fresh (never stored) and renders HTML. "Explain" validates that cited check ids/hints resolve.
- **Fix (`fix.py`)**: rule-based patches for C02/C03/C04/C08/C09/C10/C11, recomputed from the live record (never a stale captured edit), validated and staleness-guarded. Apply = snapshot (`fix:attempt-N`) -> apply -> save -> re-inspect -> before/after diff + `made_worse` + restore pointer; max 3 attempts; unknown snapshot -> 404. Unfixable checks remain `FIX_HINT`s. A model may propose text/edits but may **never** set a verdict or mark VERIFIED (see `docs/llm-seams.md`).

## RAG and embeddings (offline, labelled)

- **`src/embeddings`**: `embed` / `embed_with_mode` / `keyword_search` / `chunk_text`. Default model `all-MiniLM-L6-v2` (env `EMBEDDING_MODEL_NAME`, cache `EMBEDDING_CACHE_DIR`), loaded only when the optional `[rag]` extra and local model files exist. No network at query time. Modes are explicit: `embedding` (local model), `hash` (deterministic hashed n-gram, lexical), `keyword` (pure lexical). A fallback is never presented as the model.
- **`src/rag`**: `RagPipeline` ingests chunked docs (`source`/`page` kept), retrieves by cosine, and answers. Below `SCORE_THRESHOLD` it returns "not found" with a reason (never nearest-junk). The index records the embedding model name and refuses to mix vector spaces (`IndexModelMismatch`); rebuild starts fresh.
- **Honesty contract**: every result carries its `mode`; out-of-corpus queries do not fabricate an answer. See `docs/RAG_EMBEDDINGS.md`.

## Config, data, and safety

- **Config**: env-driven (`src/core/config.py`); `.env.dummy` documents defaults, real env wins. Production refuses wildcard/empty CORS. Default LLM provider in `config/model_config.yaml` is `openai` (`OPENAI_API_KEY`); local mode (`LLM_PROVIDER=local`) reads `TRINITY_MODEL_ENDPOINT` (falling back to `LLM_BASE_URL` in `src/llm/adapters.py`) and `TRINITY_MODEL_NAME` (optional `TRINITY_MODEL_API_KEY`), and missing credentials/endpoints yield truthful refusals.
- **Data & migrations**: `DATA_SCHEMA.json` version marker; explicit migration chain; future/corrupt markers refuse rather than guess. SQLite WAL; one writer (the API) owns the DB.
- **Safety/limits**: per-day plan limits with honest 402s; signed, deduped billing webhooks; sandboxed/allowlisted execution for worker/shell paths; no silent fallbacks that claim success.

## Frontend

Next.js (static-export capable) in `frontend/`: workspace, projects (artifacts/jobs), design records (`/designs/view` with INSPECT/FIX/EXPLAIN controls via `FixInspectExplain.tsx`, no separate Report tab), parts/fabs (`/parts-and-fabs`), chat, login, trust/about/contact/services/systems/team. The UI consumes the same-origin `/api`.

## Verification

- `pytest` suite (see README for current counts) + `ruff` clean.
- Eval runner `tools/eval/run.py` (38 prompts, PASS/FAIL/SKIP with reasons; `--require-native` to hard-fail skips).
- Route table pinned; fix/RAG/embeddings covered by unit + e2e-style tests (`tests/test_fix_mode.py`, `tests/test_rag_pipeline.py`, `tests/test_vector_store.py`).
