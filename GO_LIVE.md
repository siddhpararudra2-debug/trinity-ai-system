# GO LIVE — Remaining Items

Everything below is **verified evidence from the current build**, followed by
the items still open before a real production launch.

## Verified in this build (dummy mode, as of 2026-12-19)

- **One prompt, whole pipeline** — `python tools/e2e_smoke.py` drives it over
  the public API: `POST /api/requirements/execute` (single-domain routing),
  `POST /api/workflows/execute` (math → CAD → PCB → firmware → PCB export →
  verification), `GET /api/projects/{id}/inspect`, and artifact downloads.
  Result: 18/18 artifacts downloadable (STL/GLB/JSON + 15 PCB
  gerber/drill files). The verification node reports the connector
  honestly as UNVERIFIED because it has no catalog datasheet (the ESP32
  component now resolves from `parts.json`).
- **10 engines registered**: math, cad, pcb, firmware, verification, vision,
  research, simulation, robotics, crosscheck. On a machine without the
  native binary, pcb and firmware run as real Python fallbacks (no status
  label): pcb places, routes and checks a board; firmware generates a
  compilable C skeleton, validates pins/peripherals against an MCU
  database, and reports `COMPILED` only from a real toolchain run —
  otherwise `"static check only, not compiled"`.
- **Full pytest suite (this environment): 1095 passed / 26 skipped** (environment-gated: live LLM API keys, missing `Trinity.exe`, STEP kernel / pypdf extras). With `[cad]`+`[vision]` extras the baseline is 823 passed / 24 skipped; without extras 805 passed / 42 skipped. The six LLM transport contract tests require the declared `openai`/`anthropic` SDKs.
- **Eval baseline saved** at `data/eval/results.json`
  (`python -m tools.eval.run`, environment-conditional):
  **25 PASS / 0 FAIL / 13 SKIP of 38** with the STEP kernel installed;
  **24 PASS / 0 FAIL / 14 SKIP of 38** without it (the CI backend env).
  Every SKIP names why (native binary absent / fixture not in build).
- **Fix mode + explain (API + UI) verified:** `/api/explain` and `/api/fix/propose|apply|restore` are live (deterministic patches for C02/C03/C04/C08/C09/C10/C11, snapshot+re-inspect, max 3 attempts, stale-patch refusal, 404 on unknown snapshot), and the INSPECT/FIX/EXPLAIN controls ship on `/app/designs/view` (`frontend/components/trinity/FixInspectExplain.tsx`; no separate "Report tab").
- **RAG/embeddings (fallback path) verified:** offline embeddings with explicit `mode` (`embedding`/`hash`/`keyword`), source/page chunks, `SCORE_THRESHOLD` -> "not found" (no nearest-junk), and model-mismatch refusal. Semantic paraphrase quality is unverified on this machine because the local model is not installed (paraphrase tests skip; fallback tests pass).
- **`.env.dummy` drives behaviour with zero code edits** — auth toggle,
  plans, GST rates, trust-page copy, feedback endpoint, eval paths, part
  library paths are all read from env at startup.

## Real LLM
- Shipped default provider: `config/model_config.yaml` sets
  `default_provider: "openai"` (`OpenAIClient`, requiring `OPENAI_API_KEY`).
  With no key set, `get_adapter().available()` is `False` and LLM surfaces
  refuse truthfully instead of pretending a model is attached.
- Override provider at runtime via `LLM_PROVIDER` (or
  `TRINITY_MODEL_PROVIDER` / `MODEL_PROVIDER`): `openai` (`OPENAI_API_KEY`),
  `claude`/`anthropic` (`ANTHROPIC_API_KEY`), or `local`.
- To use a keyless local OpenAI-compatible server (Ollama, LM Studio,
  llama.cpp, vLLM), select `LLM_PROVIDER=local` (or set
  `default_provider: "local"` in `config/model_config.yaml`) and configure
  `TRINITY_MODEL_ENDPOINT` / `TRINITY_MODEL_NAME` (optional
  `TRINITY_MODEL_API_KEY`). When `TRINITY_MODEL_ENDPOINT` /
  `TRINITY_MODEL_NAME` are unset, `src/llm/adapters.py` (`get_adapter()`)
  reads `.env.dummy`'s `LLM_BASE_URL` and `LLM_MODEL_NAME` as fallbacks
  (`LLM_API_KEY` is not read by `LocalClient`). See `LLM_INTEGRATION.md`.

## Datasheets
- Datasheet facts live in `src/engines/parts/parts.json` on each catalog
  entry as optional `aliases` and a `datasheet` object holding only
  `voltage_range_v` (`[min, max]`), `pin_count`, and `package`. Unknown
  values are omitted rather than invented, and verification reports the
  check that could not run. `src/engines/parts/catalog.py` validates these
  fields strictly.
- Coverage: 11 of 165 entries carry datasheet facts (6 complete, 5 partial
  with unconfirmed keys omitted). Reference-design parts (ESP32-WROOM-32,
  STM32F407, MP1584, 10uF 1206 capacitor, 1k/2k2 R1206 resistors) and
  router default parts (esp32, regulator, imu, resistor, capacitor, LED)
  are covered. The default `POST /api/run` design prompt ("Create a 50 mm
  quadcopter frame") now ends VERIFIED with 2/2 components.
- Verification lookup resolves catalog ids, names, BOM values and aliases
  to one entry (for example `esp32` and `ESP32-WROOM-32` both resolve to
  `p-mcu-001`); the planner no longer carries local part definitions.
  Remaining entries fail with a clear "No datasheet found for part type"
  reason until confirmed facts are added. The full list of gaps is in
  `GAPS.md` under "Datasheet coverage gaps (2026-12-19)".
- Existing `data/reference/library/` records and `data/india_parts.json`
  remain separate data fixtures; swap paths via `REF_DESIGN_LIBRARY_PATH`
  etc. in `.env.dummy` if needed.

## Windows fixture run (native binary)
- pcb and firmware run as real Python fallbacks (no status label);
  their native-grade limits (real gerber content, real cross-compiles)
  are stated in each engine's module docstring.
- Building the native binary (`app/native/`, CMake/Qt) and running
  `TRINITY_REQUIRE_NATIVE=1 python -m tools.eval.run` (or the same
  command with `--require-native`) on Windows upgrades the
  native-dependent SKIPs to graded verdicts — 13 with the STEP kernel
  installed, 14 without it.

## Hosting
- `start.ps1` launches uvicorn with `--workers $TRINITY_WEB_CONCURRENCY`
  (default 1; production sets 2+ — safe because records and artifacts
  live in SQLite with WAL, so state is shared across workers, not
  per-process) plus `--proxy-headers --forwarded-allow-ips 127.0.0.1`
  for a TLS-terminating reverse proxy on the same host. The bind
  address is `-ApiHost` (default 127.0.0.1).
- Production checklist: shipped `.env.dummy` sets `TRINITY_ENV=development`
  and `TRINITY_AUTH_ENABLED=true` with dummy secrets (whereas code-level
  defaults in `src/core/config.py` without `.env.dummy` are `development`,
  `AUTH_ENABLED=false`, and wildcard CORS `*`). Setting
  `TRINITY_ENV=production` in the real environment skips loading `.env.dummy`
  (unless `TRINITY_LOAD_DUMMY_ENV=1`), enforces `validate_production_secrets()`,
  and refuses wildcard/empty `TRINITY_CORS_ORIGINS` — set real secrets,
  explicit origins, a TLS certificate at the reverse proxy, and real Razorpay
  keys after KYC. `.env.dummy` is the template; every value is swappable with
  no code edits.
- Verified: `TRINITY_WEB_CONCURRENCY=2` boots two uvicorn workers and
  `/api/health` answers on both.

## Business details
- Company: Trinity AI Systems; domain: example.com; emails:
  admin@example.com / support@example.com — all in `.env.dummy`, swappable
  with no code edits.

## Razorpay KYC
- Test-mode keys only: `RAZORPAY_KEY_ID=rzp_test_dummy`,
  `RAZORPAY_KEY_SECRET=rzp_test_secret_dummy`,
  `RAZORPAY_WEBHOOK_SECRET=whsec_dummy`. Plans configured from env/config:
  Trial (₹0, 30 days) / Pro monthly (₹499, 30 days) / Pro annual
  (₹4999, 365 days), with 18% GST split into 9% CGST + 9% SGST
  (no fixed job quotas — per-day limits are configured separately via
  `TRINITY_LIMIT_*` in `src/api/limits.py`, defaulting to `0` = unlimited
  in `.env.dummy`). No real payments processed. KYC + live keys needed.

## Domain/email
- All email addresses and domain names come from `.env.dummy`
  (`TRINITY_ADMIN_EMAIL`, `TRINITY_SUPPORT_EMAIL`, `TRINITY_DOMAIN`).
  Real domain + mailbox provisioning still open.

## Lawyer review
- Trust pages display "DRAFT, not legally reviewed" banner. Content comes
  from `.env.dummy` (`TRINITY_ABOUT_TEXT`, `TRINITY_PRIVACY_POLICY`,
  `TRINITY_TERMS_OF_SERVICE`, `TRINITY_DESIGN_OWNERSHIP`). Legal review is
  still required before production.

## Demo data mode
- **On (MVP/demo):** set `TRINITY_DEMO_DATA=1` (see `.env.dummy`). The API serves synthetic demo datasets (`data/g14.demo.json`, `data/g15.demo.json`, `data/datasheets.demo.json`) for parts prices, fab capabilities, and missing datasheet facts.
- **Always labelled:** demo data is never reported as `VERIFIED`. It carries status `DEMO` (worst rank, below `UNVERIFIED_PLACEHOLDER`) and every surface labels it DEMO (parts/fabs API `data_status`, UI purple "DEMO DATA (synthetic)" badge, design report/page warning, cross-check HTML note).
- **Safety guard:** demo mode is refused if `RAZORPAY_KEY_ID` starts with `rzp_live`. `scripts/validate-data.py --require-real` never accepts demo data (explicit `root` ignores demo mode).
- **Go live (real data):** remove `TRINITY_DEMO_DATA`, add real `data/g14.json` and `data/g15.json` with verified provenance, then run:
  - `python scripts/validate-data.py g14 --require-real`
  - `python scripts/validate-data.py g15 --require-real`

## Known dummy-mode boundary (by design, not hidden)
- The mixed prompt "Solve ..., design ..., generate PCB ..., create firmware
  ..." routed to ONE domain honestly errors at that domain; multi-domain
  execution goes through the plan → `POST /api/workflows/execute` DAG path
  (see the smoke). A real LLM attached at the `LLM-LINK:` seam decomposes
  the prompt into that multi-node plan automatically.
