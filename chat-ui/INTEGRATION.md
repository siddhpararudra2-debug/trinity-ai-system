# Chat UI integration

The standalone interface from
`https://github.com/siddhpararudra2-debug/trinityfrontend.git` is now the front
door of `trinity-ai-system`. Its markup, CSS, fonts, colors, animations, video
backdrop, history and settings behavior are unchanged. Product additions are
the **Workspace** block in the settings panel with the three links the product
needs and the Mode/Engine run controls above the composer. Every reply is
produced by the real `/api/run` backend path.

## Serving model

| URL | Served by | Source |
| --- | --- | --- |
| `/` | FastAPI, `FileResponse` | `chat-ui/chatbot.ui.html` |
| `/chatbot.ui.js` | FastAPI, `FileResponse` | `chat-ui/chatbot.ui.js` (compiled, committed) |
| `/api/...` | FastAPI router | `src/api/routes.py` |
| `/app/...` | `StaticFiles` mount | Next.js static export (`frontend/out/`) |

`src/main.py` reads `TRINITY_CHAT_UI_DIR` (default: the repository's
`chat-ui/`) and only exposes `chatbot.ui.html` and `chatbot.ui.js`; the
TypeScript source, screenshots, tools and this document stay private.
`TRINITY_UI_DIR` points at the Next.js export and is mounted at `/app`.
Mounting happens after the API router is registered, so no `/api` path is
shadowed.

The Next.js app keeps `basePath: "/app"`, so every page, font and `_next`
asset resolves under the mount. There is one origin in development, in E2E and
in the packaged bundle, so `fetch("/api/...")` needs no CORS configuration.

## Backend flow (`POST /api/run`)

The single API base constant is `API_BASE` in `chatbot.ui.ts`:

```ts
const API_BASE = (
  (window as unknown as { __TRINITY_API_BASE__?: string }).__TRINITY_API_BASE__ || '/api'
).replace(/\/+$/, '');
```

It defaults to same-origin `/api` and can be overridden before the module runs.
The fake `makeReply`/`setTimeout` responses were removed; every prompt uses the
unified backend endpoint:

1. **Run** — `POST /api/run` with `{ "prompt": "...", "mode": "inspect" }` and an
   optional `engine` when one is picked in the `Engine` dropdown. `Mode` only
   offers `inspect`. `Engine` defaults to `Auto (router)` (omitted from the body,
   so the deterministic router chooses); the dropdown is populated from
   `GET /api/engines` plus `literature`.
   - The response is one `RunResponse` envelope: `success`, `answer`, `steps`,
     `files`, `calculations`, `docs` and `errors`. No SSE stream, workflow call
     or job poll is used by this UI.
   - The response is validated only for shape (object with a `steps` array) and
     rendered from the fields the backend returned.

2. **Steps** — each entry in `steps[]` carries the engine's real output:
   `id`, `engine`, `operation`, `depends_on`, `status`
   (`queued`/`completed`/`failed`), `job_id`, `parameters`, `result`,
   `artifacts`, `validation` and `errors`. A dependency failure leaves
   downstream steps `queued` (`blocked_by_upstream`); the UI shows that status
   instead of pretending they ran.

3. **Answer** — `answer` is the backend's deterministic summary built from the
   step results. The bubble text above the result block lists each step with its
   real summary (for example `cad_generate: Quadcopter Frame · 108 triangles`).

4. **Overall failure** — HTTP 200 with `success: false` (for example a failed
   verification step) is not a transport/validation error bubble. It renders a
   `COMPLETED WITH FAILURES` chip and the failed step status, errors and
   details. An HTTP 4xx/5xx remains a `data-error="true"` bubble with
   `.error-code`, message and optional details.

5. **Errors** — HTTP error bodies are read in every shape the backend emits:
   `{ "errors": [...] }`, `{ "detail": { "code", "message", "details" } }`,
   `{ "detail": "..." }`, and FastAPI's validation `detail` array. The bubble
   shows `code`, the backend message and optional details. Timeouts show
   "Trinity took too long to respond. Please try again."; network failures show
   "Couldn't reach Trinity. Check your connection and try again." No raw
   exception text is substituted for those two cases.

6. **Artifacts** — every returned `files[]` entry becomes an `.artifact-link`
   pointing at `GET /api/artifacts/{artifact_id}`. The response is the existing
   download response with an attachment filename, so the browser saves the real
   STL/GLB/JSON/Gerber/source file. `docs[]` entries render by kind
   (`research_hit`, `literature_answer`, `literature_source`,
   `document_parse`).

## Result rendering

Each HTTP 200 assistant message renders a `.result-block` containing:

- a single `.result-chip[data-validation-status]` for the primary validation
  (the first step in `steps[]` that returned a validation verdict);
- an **Unverified data** badge when the resolved data status is not `VERIFIED`;
- the deterministic per-step bubble text plus a `.run-result` block with:
  - the overall run status and route (`engine.operation · template · mode`);
  - `answer` (`[data-testid="run-answer"]`);
  - every step (`[data-testid="run-step-<id>"]`) with its status, validation,
    one-line summary, dependencies, errors and expandable parameters/result JSON;
  - download links from `run.files` only (`.artifact-link[data-artifact-type]`);
  - `docs` entries (`[data-doc-kind]`), top-level errors (`[data-run-errors]`)
    and expandable calculations.

Data status resolution order:

1. `step.result.data_status` on any step;
2. when any step (or the routed engine) is `pcb`, `firmware` or `parts`, the
   `X-Data-Status` response header or first row of `GET /api/parts` (the
   verified-data catalog).

CAD-only results that quote no catalog data get **no** badge, because there is
no catalog claim to qualify. PCB/firmware results that cite placeholder catalog
rows show `Unverified data` with
`data-badge[data-data-status="UNVERIFIED_PLACEHOLDER"]`. Placeholder data is
never silently presented as verified.

The Mode and Engine controls sit above the composer (`.run-controls`) and are
not stored in chat history; each saved assistant message persists its own `run`
envelope. Legacy saved messages without `run` still render their stored
`artifacts` and `validation`.

## Attachments

The original file input accepts documents, CAD and PCB files. The existing
`POST /api/uploads` only accepts images, so a minimal sibling endpoint was
added:

- `POST /api/uploads/attachments` (`multipart/form-data`, field `file`);
- 31 extensions kept in step with the HTML `accept` list: `docx`, `pptx`,
  `md`, `markdown`, `step`, `stp`, `iges`, `igs`, `stl`, `dwg`, `dxf`, `3mf`,
  `obj`, `f3d`, `scad`, `3dm`, `3ds`, `sldprt`, `sldasm`, `kicad_pcb`,
  `kicad_sch`, `kicad_mod`, `brd`, `sch`, `pcb`, `pcbdoc`, `schdoc`, `gbr`,
  `ger`, `drl`, `ipc2581`;
- same `settings.max_upload_bytes` limit (5 MB) and non-empty check as the
  image endpoint;
- files are staged under a generated name and stored through
  `ArtifactManager`, so they get a checksum, database row and bounded size.

Uploads happen before planning. If the message has no text, the UI replies
locally that the files were uploaded and lists them as artifacts. **The
planner text request does not yet reference uploaded artifact ids**, and no
engine claims to parse every accepted document format. The files are stored
and downloadable, but attachment-aware planning remains future work.

## History and settings

The existing behavior is untouched: conversations live in `localStorage`
under the original keys (`trinty-chats`, `trinty-active-chat`), the history
panel restores them, and clearing history removes them from the device.

The settings panel keeps the name field, Save name and Clear all chats. A new
`Workspace` group reuses the existing `.setting-copy` typography and adds
`.workspace-links` / `.workspace-link` buttons styled from the existing
variables and spacing:

- **Projects** → `/app/projects`
- **Designs** → `/app/designs/view`
- **Parts & fabs** → `/app/parts-and-fabs`

These are real links: they navigate to the static Next.js pages served by the
same FastAPI process.

## Screenshot comparison

Baseline (original UI, seeded two-message chat, video hidden and motion frozen)
is in `chat-ui/baseline/`. The integrated capture is in
`chat-ui/integrated/`, taken from the FastAPI stack at `/`, and the diff
report is `chat-ui/comparison.json`.

| Screenshot (stable) | Changed pixels | Result |
| --- | --- | --- |
| desktop 1440×900 home | 0 / 1,296,000 | pixel-identical |
| desktop 1440×900 chat | 0 / 1,296,000 | pixel-identical |
| desktop 1440×900 settings | 41,144 / 1,296,000 (3.17%) | only the Workspace block |
| mobile 390×844 home | 0 / 329,160 | pixel-identical |
| mobile 390×844 chat | 0 / 329,160 | pixel-identical |
| mobile 390×844 settings | 40,648 / 329,160 (12.35%) | only the Workspace block |

The settings diff bounding boxes are exactly the new block
(`1092,389–1417,610` desktop; `51,389–372,610` mobile). Every existing pixel
matches. Diff images are under `chat-ui/diff/`; re-run the comparison with:

```powershell
node chat-ui/tools/capture.mjs --url http://127.0.0.1:3101 --out chat-ui/integrated
python chat-ui/tools/compare.py
```

The captures above predate the run controls and per-step result block added
for `/api/run`; they remain the historical baseline comparison for the original
integration pass. The new elements are limited to the result block (run steps,
chips, badge, artifact links, error code/details), attachment chips, run
controls, and the Workspace links. They are styled with new selectors appended
to `chatbot.ui.html`; no existing CSS rule was rewritten.

## Build and verification

`chatbot.ui.ts` is the source; `chatbot.ui.js` is committed so the Python
bundle needs no Node runtime. Rebuild with:

```powershell
npm run build:chat
```

Verification run on 2026-12-15:

- `python -m pytest -q` — 990 passed, 26 skipped.
- `python -m ruff check src tests packaging` — all checks passed.
- `npx tsc --noEmit` (frontend) — passed.
- `npm run lint` (frontend) — passed.
- `npm run build` (Next.js static export) — passed; 14 routes generated.
- `npm run build:chat` — passed.
- Chat E2E (`tests/e2e/chat-01-integration.spec.ts`) — 4/4 passed.
- Full Playwright suite — 18 tests per run, three consecutive runs:
  18 passed (1.3m), 18 passed (1.5m), 18 passed (1.3m).

The four chat E2E cases cover: a CAD request that renders a planner result and
downloads a real binary STL, a refused request shown as a backend error bubble,
placeholder parts data rendered with the Unverified data badge, and all three
Workspace links opening real pages under `/app`.
