# Trinity E2E flows

Discovery source: every `frontend/app/**/page.tsx`, every `data-testid` /
interactive panel in `frontend/components/trinity`, and the route table in
`src/api/routes.py`.

The suite covers the seven required flows. Everything else discovered is
listed after them; those pages are reachable and real, but are outside the
seven-flow scope of this suite.

## Required flows

| # | Flow | Where it lives | Spec | Status |
|---|------|----------------|------|--------|
| 1 | Submit a design request | `/` → requirement bar → `POST /api/requirements/execute` → `SpecificationPanel`, `ValidationPanel` | `flow-01-submit-design-request.spec.ts` | Present |
| 2 | Router + planner produce a visible plan | `/` → DAG panel → PLAN → `POST /api/intelligence/stream-plan` | `flow-02-planner.spec.ts` | Present |
| 3 | CAD result shown and exportable | `/` → live result → `GeometryViewer` + artifact downloads (`stl`, `glb`, `json`) | `flow-03-cad-export.spec.ts` | Present |
| 4 | PCB result shown and Gerber export works | `/` → `PCB · BOARD + VALIDATE + EXPORT` → `POST /api/execute` (`pcb/generate`, `add_net`, `validate`, `export`) | `flow-04-pcb-gerber.spec.ts` | Present. The backend already wrote the Gerber/drill set, but the panel pinned only `kicad_pcb`; the panel now also renders the Gerber/drill artifacts with download links. |
| 5 | Firmware result shown and source export works | `/` → `FIRMWARE · PIPELINE` → `create`, `select_mcu`, `configure_peripheral`, `generate`, `validate` | `flow-05-firmware-export.spec.ts` | Present |
| 6 | Inspect mode output | `/designs/view` → LOAD / REFRESH → INSPECT → `GET /api/projects/{id}/inspect` | `flow-06-inspect.spec.ts` | Present |
| 7 | Verification report display | `/designs/view` → LOAD / REFRESH → checks + `GET /api/projects/{id}/report` | `flow-07-verification-report.spec.ts` | Present |

### Required-flow details

1. **Submit a design request.** `EngineeringCommand` posts the natural-language
   text, `TrinityWorkspace` renders the returned `result.spec`,
   `validation.status`, artifacts and `job_id`. Failure path: the V1 router
   refuses unparseable text with `request_validation_error`.
2. **Planner.** `DagRunPanel` streams PLAN over SSE. With no model endpoint
   configured, the backend answers with the labeled deterministic-router plan
   (`source: deterministic_router`), never fake tokens. The UI loads the
   returned node(s) for an explicit EXECUTE; it never auto-runs. Failure path:
   text the router cannot parse ends the stream with a `plan_invalid` /
   `request_validation_error` event, rendered as `PLAN REFUSED`.
3. **CAD.** The requirement envelope carries `stl`, `glb` and `json`
   artifacts. `GeometryViewer` shows dimensions/triangles and the GLB; the
   artifact cards download the server files. The test catches download events
   and checks extensions and bytes (`glTF` magic for GLB, parseable JSON).
4. **PCB + Gerber.** `PcbPanel` generates a board, auto-wires power pins into
   nets, validates DRC, then exports. The native export returns `kicad_pcb`,
   `json`, six `gerber_*` layers and a drill file when holes exist. The test
   downloads a copper Gerber (`.gtl`, `%FSLAX` header) and the KiCad board
   (`(kicad_pcb`). Failure path: a negative board size is refused by the
   engine and shown in the panel.
5. **Firmware.** The pipeline chains the project through create → MCU →
   peripheral → generate → validate, showing each step. Generated sources are
   real artifacts (`main.cpp`, `config.h`, `platform.h`); the test downloads
   one and checks the extension/bytes. Failure path: `GPIO99` on an ESP32 is
   refused by `configure_peripheral`, shown as a failed step and panel error.
6. **Inspect.** A stored DesignRecord is loaded, then INSPECT returns
   read-only check findings and an overall verdict. The record is seeded from
   a real CAD engine result by the test, so a fresh checkout has no fixture
   dependency. Failure path: an unknown id returns 404 with the API detail.
7. **Verification report.** LOAD / REFRESH fetches the stored record, the
   fresh inspect report and the server-rendered HTML report in one action.
   Assertions cover the verdict pill, the check list (`C00`, `C01`, evidence)
   and the sandboxed report iframe. Failure path: unknown record is a visible
   404 refusal, not a hang.

## Other discovered user-facing flows

These exist but are not part of the seven required flows:

- `/systems`, `/about`, `/services`, `/team`, `/trust`, `/contact` — narrative
  and policy pages. `/trust` reads `/api/trust/{about,privacy,terms,ownership}`.
- `/parts-and-fabs` — parts catalog and fab search (`/api/parts`,
  `/api/fabs`, `/api/fabs/search`). Prices/fab capabilities are honestly
  incomplete (G14/G15).
- `/projects` — project/job/artifact listings, saved projects, BOM CSV/XLSX
  downloads (`/api/jobs`, `/api/artifacts`, `/api/projects`, `/api/projects/{id}/bom.*`).
- `/designs/view` — besides Inspect/report, the page can BUILD FROM ENGINES,
  save edited record fields, show snapshots, and run Fix propose/apply/restore.
- `/login` — account login (`POST /api/login`); auth is disabled for E2E.
- `/chat` — chat surface, not one of the required engine flows.
- Home workspace, not covered as separate required flows:
  - Research `search`, Simulation `simulate`, Robotics `kinematics`
    /`trajectory_plan`, Vision upload/transform consoles.
  - DAG `EXECUTE PIPELINE` (math evaluate/solve workflow) and node editing.
  - Agent workbench (`/api/agents/{role}/run`) — with no model attached it
    renders the real `capability_unavailable` refusal.
  - Reference promote/corrections, STEP export, firmware zip export, BOM
    rebuild/priced BOM endpoints.
- The native backend also exposes `GET /api/health`, `GET /api/engines`,
  `POST /api/workflows/execute`, `POST /api/cad/*`, `POST /api/rag/*`,
  `POST /api/feedback`, `GET /api/update/check`, `POST /api/update/apply`.

## Environment decisions

- No real LLM and no credentials: all provider env vars are blanked for the
  E2E backend. The planner therefore exercises the existing deterministic
  router fallback (`source: deterministic_router`). No mock provider exists in
  the codebase; `LLMAdapter(mock=True)` intentionally raises.
- Native mode: if `app/native/build/release-vcpkg/Release/Trinity.exe` exists,
  the backend gets `TRINITY_NATIVE_EXEC` and the engine specs assert native
  results. Otherwise the same specs assert the truthful
  capability-unavailable path and are tagged `@no-native`.
- The suite uses one dedicated origin (`127.0.0.1:3101`) with
  `reuseExistingServer: false`: the launcher builds the Next static export,
  then FastAPI serves the chat UI at `/`, the export at `/app` and the API at
  `/api` from that single process.
- The verification/inspect records are created from a real CAD engine result
  at test time; no committed design-record fixture is required.
