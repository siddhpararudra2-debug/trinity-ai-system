# Chat UI integration

The standalone interface from
`https://github.com/siddhpararudra2-debug/trinityfrontend.git` is now the front
door of `trinity-ai-system`. Its markup, CSS, fonts, colors, animations, video
backdrop, mascot, history and settings behavior are unchanged. The only visual
addition is a **Workspace** block in the settings panel with the three links the
product needs. Every reply is produced by the real planner/engine path.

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

## Backend flow (no second router)

The single API base constant is `API_BASE` in `chatbot.ui.ts`:

```ts
const API_BASE = (
  (window as unknown as { __TRINITY_API_BASE__?: string }).__TRINITY_API_BASE__ || '/api'
).replace(/\/+$/, '');
```

It defaults to same-origin `/api` and can be overridden before the module runs.
The fake `makeReply`/`setTimeout` responses were removed; all four request
shapes use the existing backend:

1. **Plan** — `POST /api/intelligence/stream-plan` with `{ "text": "..." }`.
   The client parses the SSE `data:` frames and keeps the `final` frame.
   - With no model endpoint configured, the backend answers with
     `fallback: "deterministic_router"`, the already-executed `job` envelope
     and a one-node plan. The UI renders that envelope directly; it does not
     re-plan or call a second router.
   - With a model configured, `final.plan.nodes` is the validated executable
     plan. The UI sends exactly those nodes to
     `POST /api/workflows/execute`, then polls
     `GET /api/jobs/{job_id}`.
   - SSE `{ "type": "error", "message": {...} }` frames and non-2xx responses
     become the same bubble error shape as HTTP failures.

2. **Execute** — model plans go through `POST /api/workflows/execute`. The
   response's node list supplies job ids, artifacts and errors.

3. **Job status** — `GET /api/jobs/{job_id}` is polled with a 400 ms initial
   delay, ×1.5 backoff, 2 s cap and a 120 s overall deadline. A terminal
   `completed`/`failed` response ends the poll.

   **Honest limitation:** job execution in this backend is synchronous.
   `/api/intelligence/stream-plan` runs the deterministic tool before it emits
   the final frame, and `/api/workflows/execute` runs all nodes before it
   responds, so the job is already terminal when the first poll happens. The
   poll is a real read of the persisted job and it confirms the terminal state,
   but it is not an asynchronous compute wait. The UI keeps the mascot in its
   `working` state and shows the typing row for the whole request.

4. **Errors** — HTTP error bodies are read in every shape the backend emits:
   `{ "errors": [...] }`, `{ "detail": { "code", "message", "details" } }`,
   `{ "detail": "..." }`, FastAPI's validation `detail` array, and SSE error
   frames. The bubble shows `code`, the backend message and optional details.
   Timeouts show "Trinity took too long to respond. Please try again.";
   network failures show "Couldn't reach Trinity. Check your connection and
   try again." No raw exception text is substituted for those two cases.

5. **Artifacts** — every returned `artifact_id` becomes an
   `.artifact-link` pointing at `GET /api/artifacts/{artifact_id}`. The
   response is the existing download response with an attachment filename, so
   the browser saves the real STL/GLB/JSON/Gerber/source file.

## Result rendering

Each successful assistant message renders a `.result-block` containing:

- a validation chip when the envelope has `validation.status`
  (`VALIDATED`/`VERIFIED` green, `FAILED` red, other statuses neutral);
- the text summary from `result.summary`, `result.answer`, `result.message`,
  a CAD type/triangle summary, or a PCB component count — all read from the
  engine result, never invented;
- artifact download links;
- an **Unverified data** badge when the resolved data status is not
  `VERIFIED`.

Data status resolution order:

1. `envelope.data_status`
2. `envelope.result.data_status`
3. `job.result.data_status`
4. for `pcb`, `firmware` and `parts` results only, the `X-Data-Status`
   response header or first row of `GET /api/parts` (the verified-data
   catalog).

CAD-only results that quote no catalog data get **no** badge, because there is
no catalog claim to qualify. PCB/firmware results that cite placeholder
catalog rows show `Unverified data` with
`data-badge[data-data-status="UNVERIFIED_PLACEHOLDER"]`. Placeholder data is
never silently presented as verified.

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

New elements are limited to the result block (chips, badge, artifact links,
error code/details), attachment chips, and the Workspace links. They are
styled only with new selectors appended to `chatbot.ui.html`; a diff against
the upstream file is **26 insertions, 0 deletions** — no existing CSS rule,
markup node or script line was changed.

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
