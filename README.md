# Trinity AI

## Overview

Trinity is an AI-assisted hardware design system for embedded systems development. It integrates CAD, PCB, and firmware tools into a unified workflow with an LLM-independent core: deterministic engines grade their own outputs, a strict 38-prompt eval set guards against regressions, and every unverifiable claim is refused with a stated reason instead of a fake pass.

## Current status (counts as of 2026-12-19)

- **Backend**: 10 engines registered — math, cad, pcb, firmware, verification, vision, research, simulation, robotics, crosscheck. Without the native binary, pcb, firmware, simulation, robotics, vision and research run real Python fallbacks (no status label): pcb places, routes and design-checks a board; firmware validates pins/peripherals against an MCU database and labels builds `COMPILED` only when a real toolchain ran, else `"static check only, not compiled"`. The native bridge is still preferred whenever `Trinity.exe` exists.
- **Built** (M20–M33 + Stage 14/15 items landed): design record + cross-checks + verified report, data layer + schema migration, projects/snapshots and BOM flows (CSV, priced CSV, XLSX), reference library, India parts catalog, JWT accounts, billing (plans, GST, signed deduped webhooks), trust pages, per-day plans & limits, single/multi-domain router, eval runner with `--require-native` enforcement, and Stage 14's A1–A7 / B1–B3 work (XLSX BOM, enclosure lid, eval fixtures, CAD audit, RAG retrieval, deterministic router, explain/fix, native audit, workers, sandbox). Stage 15 items 1-2 landed real PCB and firmware Python fallbacks; fix mode and offline embeddings are implemented (see below).
- **Open**: M34 (business basics — the feedback route and analytics flag exist; error reports, events and the feedback CLI are still pending), M35 (launch check), and production hosting follow-ups — TLS certificate provisioning and the reverse proxy itself (see `GO_LIVE.md` -> Hosting).
- **Migration plan**: [docs/MIGRATION_PLAN.md](docs/MIGRATION_PLAN.md) — repo audit plus a reversible, stage-by-stage plan to move the deterministic core to Rust (with Go services, retained C++ GUI/OpenCV, and Python adapters). Plan only; no Rust or Go code has shipped.
- **UI**: `/` chat UI (standalone interface in `chat-ui/`), `/app` engineering workspace (command bar + live engine consoles), `/app/projects` artifacts & jobs (live catalog), `/app/designs/view` design-record page (checks, report, inspect/fix/explain controls), `/app/parts-and-fabs` parts & fabs browser, `/app/chat`, `/app/login`, `/app/trust` (plus about/contact/services/systems/team).

## Getting started

```powershell
.\start.ps1      # starts the API, waits for real readiness, opens the chat UI
```

The API is the whole stack: one process serves the chat UI at `/`, the
Next.js static export at `/app`, and every `/api` route on the same origin
(default `http://127.0.0.1:8000`). There is no separate web server or web
port. `run.bat` is the double-clickable wrapper around `start.ps1`, and
`python desktop.py` opens the same stack in a native window (or the system
browser when pywebview is not installed).

API only (the UIs need `TRINITY_CHAT_UI_DIR` and `TRINITY_UI_DIR`):

```powershell
python -m uvicorn src.main:app --host 127.0.0.1 --port 8000
```

Packaging (Windows): `powershell -File packaging/package.ps1` assembles
`packaging/dist/TrinityAI-<version>-win64/` (native engine, frozen API,
`chat-ui/`, `web/`, launcher), smoke-tests it, and zips it.
`packaging/build_installer.ps1` compiles the Inno Setup installer and
smoke-tests the installed copy; `packaging/verify_release.ps1` verifies a
built artifact when given `-BundleZip <zip>`, or a published release when
run without it.

Production serving (details in `GO_LIVE.md` -> Hosting):

- **Code vs `.env.dummy` defaults**: without `.env.dummy`, `src/core/config.py` defaults to `TRINITY_ENV=development`, `TRINITY_AUTH_ENABLED=false`, and `CORS_ORIGINS=("*",)`. From a repo checkout, `.env.dummy` is loaded automatically outside `TRINITY_ENV=production` and sets `TRINITY_ENV=development`, `TRINITY_AUTH_ENABLED=true`, explicit `TRINITY_CORS_ORIGINS`, and dummy secrets requiring replacement before production.
- `TRINITY_ENV=production` skips loading `.env.dummy` (unless `TRINITY_LOAD_DUMMY_ENV=1`) and enforces `validate_production_secrets()` plus explicit non-wildcard `TRINITY_CORS_ORIGINS` at startup.
- `TRINITY_CHAT_UI_DIR` (chat UI at `/`) and `TRINITY_UI_DIR` (Next export at `/app`) point the API at the two UI directories; the launchers set both.
- Worker count via `TRINITY_WEB_CONCURRENCY` (uvicorn `--workers`; SQLite runs in WAL mode and records/artifacts are DB-backed, so workers share state).
- TLS terminates at the reverse proxy on the same host (`--proxy-headers --forwarded-allow-ips 127.0.0.1` is pre-wired).

## Running tests

```powershell
pytest tests/                           # full suite (isolated in tmp_path, randomized via pytest-randomly)
python scripts/check_test_isolation.py  # full randomized run + per-file isolation + zero writes to data/
python tools/eval/run.py                # 25 PASS / 0 FAIL / 13 SKIP of 38 (with the STEP kernel)
pytest tests/test_native_gerber.py -q   # real native Gerber export + pcb-tools + renders
```

- **Shared test fixtures (`tests/conftest.py`)**: autouse isolation redirects `settings.storage_root` and `settings.db_path` to a per-test `tmp_storage` directory so no test writes to `data/`. Tests can request `tmp_storage` (`Path`), `isolated_env` (clears ambient provider/auth/native env overrides), `reset_registry` (restores `src.engines.registry.registry`), and `test_client` (lifespan-backed FastAPI `TestClient` supporting both sync and async routes). Run `python scripts/check_test_isolation.py --all-files` to verify every `test_*.py` file in isolation.

- The skips are environmental, not failures: some need live LLM API keys, some need `Trinity.exe` via `TRINITY_NATIVE_EXEC`, and some need optional extras (`[cad]` STEP kernel, `[vision]`/pypdf). In a full-extras + native environment the baseline recorded in docs is 823 passed / 24 skipped; without extras 805 passed / 42 skipped.
- Gerber fixtures: `pytest tests/test_native_gerber.py -q` exports the three boards in `tests/gerber-fixtures/src/` through the real `Trinity.exe --exec`, validates every `.gtl/.gbl/.gts/.gbs/.gto/.gko/.drl` with `pcb-tools`, and re-renders the review sheets with tracespace. It skips only when `Trinity.exe` is absent. The tools live in `tools/gerber/` (`python -m venv tools/gerber/.venv` + `pip install pcb-tools`, then `npm install --prefix tools/gerber`); committed outputs, renders, and visual findings are under `tests/gerber-fixtures/`.
- Eval: native-dependent prompts SKIP with their reason; `--require-native` upgrades every SKIP to a FAIL for Windows-run enforcement. Without the STEP kernel the baseline is 24 PASS / 0 FAIL / 14 SKIP. The saved baseline (`data/eval/results.json`) is deterministic — volatile temp paths and artifact hashes are scrubbed at save time.

### Eval set

38 prompts: cad (10), pcb (9), firmware (6), math (7), mixed (6).

## Conventions

- **Convention 9**: parts carry `bom_value`, `bom_package`, `source` (required with a price), `price_note` (required when null).
- **Datasheet facts**: `src/engines/parts/parts.json` entries carry optional `aliases` and `datasheet` (`voltage_range_v`, `pin_count`, `package`); omitted facts are reported as checks that could not run. Verification resolves aliases such as `esp32` and `ESP32-WROOM-32` to one entry, and the default `cad_pcb_firmware_verify` `/api/run` flow ends VERIFIED (2/2) from catalog data. 11 of 165 entries currently carry datasheet facts (6 complete, 5 partial); remaining gaps are listed in `GAPS.md`.
- **Price stale after 90 days**: label it, never hide it. Totals say "N of M lines priced".

## API

92 routes under `/api` (live router table in `src/api/routes.py`; the advertised reference paths are pinned by `tests/test_route_table.py`). Full reference: [docs/API.md](docs/API.md).

Key groups:
- Health/auth: `GET /api/health`, `POST /api/login`
- Engines/jobs: `GET /api/engines`, `POST /api/execute`, `POST /api/engines/{math|cad|pcb|firmware|verification|crosscheck|research|robotics|simulation|vision|literature}`, `GET /api/jobs`, `GET /api/jobs/{job_id}`, `GET /api/artifacts/{artifact_id}`
- Projects/records: `GET/PUT /api/projects/{id}`, `GET /api/projects`, `/api/projects/{id}/inspect`, `/report`, `/explain`, `/fix`, `/fix/propose/{id}`, `/fix/apply/{id}`, `/fix/restore/{id}`, snapshots, BOM (`/bom.csv`, `/bom.xlsx`, `/bom-priced.csv`, `/bom/rebuild`)
- Reference/parts: `/api/reference`, `/api/reference/candidates/{design_id}`, `/api/match?tags=`, `/api/parts`, `/api/fabs`, `/api/projects/from-reference/{design_id}`
- CAD/math: `/api/cad/generate|families|nest|drawings`, `/api/cad/catalog`, `/api/math/solve`
- Routing/agents/workflows: `/api/requirements/execute`, `/api/intelligence/stream-plan` (SSE), `/api/agents/{role}/run`, `/api/workflows/execute`
- Ops/trust: `/api/uploads`, `/api/update/check`, `/api/update/apply`, `/api/trust/{about,privacy,terms,ownership}`, `/api/feedback`

## Design record flow

1. Create a record by copying a reference design (`POST /api/projects/from-reference/{design_id}`) or by saving a full record (`PUT /api/projects/{id}`).
2. List/get records via `/api/projects` (the design record is also viewable in the UI at `/app/designs/view`; the `/projects` UI page is the artifacts & jobs view).
3. Inspect and report: `/api/projects/{id}/inspect` (read-only) and `/api/projects/{id}/report` (HTML report; deterministic checks C00–C11 run fresh on every request).
4. Explain/fix: `GET /api/explain?record_id=...` validates cited check ids; `POST /api/fix/propose/{id}` proposes deterministic patches for a FAILED record; `POST /api/fix/apply/{id}` snapshots, applies, saves, re-inspects and returns before/after + `made_worse` + restore pointer (max 3 attempts, stale/invalid patches refused); `POST /api/fix/restore/{id}?snapshot_id=...` restores a snapshot.
5. BOM: `/api/projects/{id}/bom.csv`, `/bom-priced.csv`, `/bom.xlsx`; rebuild from PCB via `/api/projects/{id}/bom/rebuild`.
6. Snapshots: list/compare/restore via `/api/projects/{id}/snapshots*`.

## Fix mode (deterministic, reversible)

- Rule-based patches exist for implemented check IDs: **C02, C03, C04, C08, C09, C10, C11** (`src/engines/crosscheck/fix.py`). Each patch is recomputed from the live record and validated through `DesignRecord.from_dict`; stale patches are refused.
- Apply flow: snapshot (reason `fix:attempt-N`) -> apply -> save -> re-run report. Response includes before/after status and fail/warn counts, a diff, `made_worse`, and a `restore_snapshot_id`. Attempts are capped at 3 (server-side). Unknown snapshot ids return 404.
- Unfixable checks remain hints (see `FIX_HINTS` in the report). Verdicts are never set by a model; they are computed by the checks.
- The INSPECT / FIX / EXPLAIN controls ship on `/app/designs/view` (`frontend/components/trinity/FixInspectExplain.tsx`, no separate "Report tab"), backed by the API flow covered in `tests/test_fix_mode.py` and `tests/test_fix_inspect_explain_g22.py`.

## RAG / embeddings (offline, honest fallbacks)

- `src/embeddings` provides `embed`/`embed_with_mode`/`keyword_search` and `chunk_text`. Default model is `all-MiniLM-L6-v2` (env `EMBEDDING_MODEL_NAME`, cache `EMBEDDING_CACHE_DIR`), loaded only when the optional `[rag]` extra/model files are present. No network call at query time.
- Modes are explicit and never disguised: `"embedding"` (local model), `"hash"` (deterministic hashed n-gram, lexical), `"keyword"` (pure lexical fallback). Results carry their `mode`.
- `src/rag` (`RagPipeline` / `retrieve` / `answer_question`) chunks with `source`/`page` metadata, scores with cosine, and returns **"not found"** (with reason) when the top score is below `SCORE_THRESHOLD` — it never returns nearest junk as an answer.
- Index/model safety: the index records the embedding model name and refuses to mix vector spaces (`IndexModelMismatch` / clear error); rebuild starts fresh. See [docs/RAG_EMBEDDINGS.md](docs/RAG_EMBEDDINGS.md) and [docs/llm-seams.md](docs/llm-seams.md).

## LLM integration

- Shipped default provider: `config/model_config.yaml` sets `default_provider: "openai"` (requiring `OPENAI_API_KEY`; without a key, `get_adapter().available()` is `False` and LLM surfaces refuse truthfully or use deterministic fallbacks). Override at runtime via `LLM_PROVIDER`, `TRINITY_MODEL_PROVIDER`, or `MODEL_PROVIDER` (`local`, `openai`, `claude`/`anthropic`). See [LLM_INTEGRATION.md](LLM_INTEGRATION.md).
- Keyless local adapter (`LLM_PROVIDER=local`): `LocalClient` reads `TRINITY_MODEL_ENDPOINT` (full OpenAI-compatible `chat/completions` URL), `TRINITY_MODEL_NAME`, and optional `TRINITY_MODEL_API_KEY`; `src/llm/adapters.py` (`get_adapter()`) also reads `LLM_BASE_URL` and `LLM_MODEL_NAME` from `.env.dummy` as fallbacks when `TRINITY_MODEL_ENDPOINT` / `TRINITY_MODEL_NAME` are unset (`.env.dummy`'s `LLM_API_KEY` is not read — use `TRINITY_MODEL_API_KEY` for local gateways).
- Models may propose plans/edits/text; they never set check verdicts or mark a record VERIFIED (see [docs/llm-seams.md](docs/llm-seams.md)).

## Docs

- [docs/API.md](docs/API.md) — route reference
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — system architecture
- [docs/RAG_EMBEDDINGS.md](docs/RAG_EMBEDDINGS.md) — embeddings/RAG behavior and limits
- [docs/llm-seams.md](docs/llm-seams.md) — model seams and the never-side rules
- [docs/MIGRATION_PLAN.md](docs/MIGRATION_PLAN.md) — Rust/Go migration plan (plan only)
- [GO_LIVE.md](GO_LIVE.md) — production readiness / remaining items
- [LLM_INTEGRATION.md](LLM_INTEGRATION.md) — LLM adapter details
