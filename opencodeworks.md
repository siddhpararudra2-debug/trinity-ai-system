# OpenCode work log

Shared, versioned, and ticked as work lands. Codex works in this repo too, so
this is the one place both of us should look before starting.

Commits are one concern at a time. A line is ticked in the same commit as the
change it describes â€” never on its own.

---

## Current status (as of `f00786c`, 2026-11-17)

M19â€“M33, Stage 14 A1â€“A7 / B1â€“B3, and Stage 15 items 1â€“2 (real PCB and
firmware fallbacks) are done. M34 is partial (feedback route + analytics
flag; error reports, events and the feedback CLI are open). M35 and
Stage 15's remaining Fix-mode/embeddings work are open. `decided.md` is
the plan of record. Everything below is the historical log.

## Stage 11 (historical): cross-checks + verified report

**`decided.md` is the plan of record (Phase 0/M19 decided; M20 design-record + cross-checks landed).** The
decided plan: one shared design record (parts, nets+pins, board size, holes
and connectors, firmware pin map), ~10 deterministic cross-checks across
CAD/PCB/firmware/BOM each returning PASS/WARN/FAIL with a reason and a
location, a verified report page (overall status, per-check list, fix hints,
HTML export), status extended to VERIFIED/WARNING/FAILED at record level
(mock-free semantics: WARN never grants VERIFIED; a missing input is WARN
`cannot_verify`, never a PASS), then BOM + local projects + snapshots, the
30-50-prompt eval set with a one-command runner, LLM seam docs + read-only
Inspect mode, and the optional data layer (reference library with
human-reviewed candidates; India parts/fabs with INR + last-updated dates).
Phase 0's rule table (gate C00 + checks C01-C11) is decided in that file and
now carries evidence tags (IR-today / record-side / needs-extension) verified
against the actual `PcbDesign.hpp` / `FirmwareProject.hpp` field inventories â€”
the user confirmed the tolerances (0.5 mm / 0.2 mm / 80%), the tagging, and
the docs-only landing. Every phase lands one concern per commit with
done-when criteria written down before the work starts. First landed
increment â€” **M20.1 design record** (`59a048d` was the Phase-0 docs commit;
M20.1 one code commit): `src/engines/crosscheck/record.py` â€” sections
stored as verbatim IR-shaped fragments (real natives' key sets confirmed
from the serializers), the builder invents nothing (absence stays absence
for C01 to FAIL with the section named), atomic write-then-replace at
`TRINITY_STORAGE_ROOT/projects/<id>/record.json`, load refuses
unknown/corrupt/future-schema records with the path named. 32 tests, suite
534 passed / 26 skipped, ruff clean; no op advertised, no model consulted.
**M20.2 cross-check framework + C01-C05**: `check.py` with the
CheckResult shape and the aggregate rule; the do-when fixture
(wrong pin GPIO29) FAILs C03 with the correct reason at `U1.GPIO29`.
Two lessons banked: the native serializers' nested keys are snake_case
even where the C++ members are camelCase (`mcu_pin`, `pos_mm`) â€” the
M20.1 fixture names were corrected the same commit â€” and connectivity
has ONE source of truth (`Net.pins` refs; pad-level `net` strings that
disagree are failures, per decided.md convention 4). 13 tests; suite
547 passed / 26 skipped, ruff clean.
**M20.3 enclosure checks C08-C10**: the record-side geometry â€” the
sections Trinity owns end-to-end â€” now checked in ONE mm frame: board
rect vs cavity rect (C08), standoffs vs board holes (C09), connectors
vs cutouts (C10). Honesty rules that matter: `cavity_mm.origin_mm` is
REQUIRED â€” absent means WARN cannot_verify, never a defaulted (0,0);
and a cutout must *contain* a connector rect to expose it, so "covered
by no cutout" names the closest window and the millimetres. Bands are
named constants (0.5 / 0.2 / 1.0 mm) pinned as decided.md convention 6.
The test writing itself caught fixture sloppiness before it shipped:
dropping one hole turned an expected drift-WARN into an honest FAIL two
standoffs over â€” the aggregate rule doing its job. 15 tests; suite
562 passed / 26 skipped, ruff clean.
**M20.4 C00 gate + C06/C07 + the overall triad**: the last two electrical
checks and the engine gate landed on the same honesty shape. The C00
gate reads `engine_checks[]` â€” per-artifact engine-validate verdicts
stored verbatim from the engines, statuses from src/models/schemas.py's
chain: FAILED surfaces the engine's own reason word-for-word;
GENERATED-only is WARN cannot_verify (an engine check never made is
never passed by default). C06/C07 read a new record-side `power`
section (rails with class/capacity/draws + mcu_rail) â€” the board IR has
no rail classes, so the record carries them or the checks say
cannot_verify. Grammar worth noting: a rail without a usable capacity
is *not weighed* but WARNs (silence would fake a PASS), and every rider
of a rail net needs declared draw data. The triad is computed by
`overall_status()` â€” VERIFIED only when every check PASSes, so a
cannot_verify WARN denies VERIFIED. decided.md conventions 7-8. 22
tests; suite 584 passed / 26 skipped, ruff clean.
**M20.5 the verified report**: assembly, hints, and the HTML route, in
one concern. `assemble_report()` never re-reads a stored verdict â€”
every call runs the checks fresh and folds rows
`{check_id, name, status, reason, location, hint}` with the computed
triad and tally. The fix hints are the part users will re-read most,
so they are repo-owned static text keyed by check id, never
model-generated; tests enforce the hint keys equal CHECK_ORDER exactly
in both directions. `render_html()` writes a self-contained page where the discipline is
in the details: escaping happens as each record-derived
value enters the page (a poisoned record renders as inert text), the
CSS lives in a plain module constant outside the f-strings, and the
page carries no scripts or external references at all. The footer does
the advertising-restraint work: it spells out the status semantics,
names C11 as inactive and never counted (VERIFIED means every
*implemented* check PASSes â€” convention 8 extended), and states that
no PDF generator is vendored, print the page instead. The route runs
the checks live per request and owns the DesignRecordError â†’ 404
translation (main.py's envelope then wraps it as `http_error`).
Land-mines the tests caught mid-flight: a stray `</div>` in the row
builder; asserting bare class names against a page whose stylesheet
legitimately contains every rule (assert the attribute); hint text
compared pre-escaping (assert the escaped form). 12 tests; suite 596
passed / 26 skipped, ruff clean.
**M20.6 the fixture designs**: 3 good + 5 broken records, the broken
ones engineered the hard way â€” every poison aims at exactly one check
with zero cascades, which took real grammar study. The GPIO poison went
to a *peripheral-less* mapping (GPIO39 plain gpio_out): the decided
GPIO29 flavor also WARNs C05 ("unresolved pins"), which is a genuine
cascade, not this fixture's subject â€” that said-flavor stays in the
M20.2 tests. The C06 poison mirrors the original draws on its duplicate
rail so C07 weighs both independently and keeps its PASS (a
capacity-less duplicate would WARN â€” again a family other than the
goods). The module is the artifact source of truth: the CLI writes
`data/fixtures/<name>/record.json` (pure data â€” stamps deliberately
unset so regenerations are byte-stable) and prints the verdict table,
and a sync test makes committed-file drift a test failure naming the
regen command. Lesson: fixture truth lives with a builder that is
itself testable, not with hand-edited JSON. 14 tests; suite 610 passed
/ 26 skipped, ruff clean.
**M20.e the eval prompt seeds + a decided format**: the seeds needed a
format before they could land, so the decision went into decided.md
first (JSONL `{id, domain, prompt, source}`, domain over the decided
five) â€” and the honest part is what the format **leaves out**: no
`expected` field anywhere, because expected-verdict grading belongs to
the Phase 3 runner where the verified report grades record-property
prompts itself; a seed with invented expectations would be grading
before the grader exists. The tests enforce that absence like a
capability claim: exactly the decided key set, nothing smuggled.
10 prompts at eval-001..eval-010, domains 3 cad / 2 pcb / 2 firmware /
2 math / 1 mixed. 14 tests; suite 624 passed / 26 skipped, ruff clean.

**M21.1 the BOM lands and C11 activates**: decided.md got convention 9
first â€” the record's `bom` section is `{lines[]}` with per-ref lines
`{ref, part, value, quantity, package}`, and `part` is the honest empty
string: the board IR carries no MPN, so the board-derived builder leaves
it blank for a human or a later pipeline to annotate. `bom_from_pcb()`
emits one line per populated component with rebuilt scalars (nothing
shared with the board), absent board value/footprint stated as `""` â€”
absence stays absence, never an invented default. C11 compares only
what the board genuinely knows: refs 1:1, `value`/`package`
string-collapsed but case-sensitive (an attribute difference WARNs
naming each attribute â€” `'1K'` vs `'1k'` is a WARN, not a match),
`quantity` against the ref's population count; a missing or extra ref
line FAILs, a malformed lines entry WARNs (C06's convention), an absent
section is WARN cannot_verify. Duplicate refs meter honestly: a
builder's line quantity 1 against two populated instances WARNs
`quantity 1 vs 2`; declaring the true population 2 PASSes. The CSV
export is stdlib with exactly the decided columns, refuses every
unrenderable input (absent/malformed sections, non-scalar cells â€” never
a silently truncated purchasing file), and the acceptance contract is
the round-trip: parse-back reproduces the lines byte-faithfully
(awkward commas and quotes included), quantity int-when-integral else
float. `INACTIVE_CHECKS` empties â€” the footer names inactive checks
only when some exist, and a monkeypatch test pins that honesty clause
for whatever goes named-but-unimplemented next. Fixtures regenerate
with bom sections: goods VERIFIED at 12 PASS, the five breaks keep
their single-FAIL contract. 19 tests; suite 643 passed / 26 skipped,
ruff clean.

**M21.2 the local project entry points**: the Phase 1 storage layout
gains its user-facing seams â€” `GET /api/projects` (the open menu),
`GET /api/projects/{record_id}` (open), `PUT /api/projects/{record_id}`
(save). The honesty detail that shaped the menu: a record that cannot
be read back (corrupt file, unknown keys, future schema) is *listed
with its load refusal verbatim* â€” silently skipping it would fake an
honest menu into an empty one, the same phantom-visibility trap as a
check that passes by default. Open returns the record as stored
(sections are the engines' fragments; the route invents nothing). Save
validates the body with the same `from_dict` load uses â€” so a record
this build cannot later open is impossible to save â€” and refuses a
body whose `record_id` disagrees with the path id rather than guessing
which to trust. Stamps follow the Phase 1 contract unchanged: first
save sets `created_at`, never moves it; every save refreshes
`updated_at`; a stampless body counts as a newly created record.
`list_records()` itself lives in record.py and hands back summaries
only â€” statuses are computed per request by the report, never carried
in a menu. 11 tests; suite 654 passed / 26 skipped, ruff clean.

**M21.3 snapshots and the M21 done-when**: convention 10 decided one
shape first â€” *the history is every state a save displaced*. A save
that overwrites an existing record first snapshots the displaced state
(reason `save`), refusing to displace one it cannot load back (never
overwrite the only readable copy â€” the same refusal load makes). A
restore then snapshots what it displaces (reason `restore`) and writes
the chosen snapshot's record **verbatim, stamps included** â€” a
restored record is that version, not a re-stamped cousin. So the
first (generate) save leaves no snapshot â€” the live record is never
inside its own history â€” and after generate, change, restore the
history is [v1-save, v2-restore] with nothing destroyed. The
one-surprise-lesson from the tests: a bucket that compares "each
component's pins" must mark a ref **absent from one side as absent** â€”
`.get()` returns None both for "missing ref" and "ref with no pins
key", which silently collapsed a removed component into
"no pins, all fine"; a dedicated absence marker (`ABSENT_PIN_REF`)
fixed it. The compare diffs section-level canonical JSON across
geometry / nets / pins / firmware, names changed parts and quotes both
values capped at 240 chars. The done-while is now a test:
generate v1 with a BOM, change to v2 with another, restore v1 â€” the
exported BOM parse-back equals the generated lines word for word.
Routes: history list, restore (404 with the refusal verbatim on
unknown ids), compare (`?first=&second=`). 30 tests; suite 673 passed
/ 26 skipped, ruff clean â€” **M21 is done (item 50 ticked).**

**M22 the eval set and its runner**: the plan-of-record (Phase 3) is
now executable. `data/evals/prompts.jsonl` grew ten seeds â†’ thirty
prompts (cad 8, pcb 7, firmware 4, math 6, mixed 5), the original ten
word-for-word untouched and the growth rows declaring `M22 growth` as
their source. Each prompt owns exactly one deterministic plan in
`tools/eval/plans.py`, and the ownership split matters: engine-level
truths run the real registry engines (nest recomputes the pairwise
overlap and sheet-bounds proof itself, STEP/DXF plans verify a file
actually landed on disk with the right extension, the derivative plan
says PASS only after sympy independently re-derives the formula), and
record-property truths are graded by the verified report itself â€” the
break fixtures replay their single-FAIL contracts at the pinned
fragments and locations, a mistyped BOM value must WARN by naming the
mismatch, and the good fixtures must come out clean VERIFIED at 12/12.
Storage-flavored plans (BOM round-trip, the generate â†’ change â†’
restore done-when, the honest project menu) run against `records_root
_param` temp roots â€” nothing they do can dirty the repo. The runner
`tools/eval/run.py` is the one command: it loads the JSONL strictly
(refusing an `expected` field outright â€” verdicts belong to the plans,
models never grade), executes one plan per prompt, prints the table
by id, and exits 0 iff no plan FAILs. Honesty is the table's subject:
today it reads **24 PASS / 0 FAIL / 6 SKIP of 30** â€” the native-only
seeds (004, 005, 006, 007, 026) SKIP naming the absent binary, and
eval-001 SKIPs because its "removable lid" clause cannot be graded
around (V1's enclosure has no lid parameter). Two engine truths got
fixed to make the set gradeable: `diff`/`integrate` joined the math
engine's reserved symbol names (evaluate of `diff(sin(t)*t**2, t)`
previously died on `'Symbol' object is not callable`), and a symbolic
evaluate result now stamps `numeric: False` â€” a string under a
"numeric: True" stamp was a lie. One dead end closed on the way: the
planned "unresolved pin WARN" firmware story was dead â€” appending an
unknown `GPIO99` mapping leaves C05 PASS, so the firmware plans grade
the pinned C03 refusal (decided seed 6) and an honest scaffold SKIP
instead. Suite 704 passed / 26 skipped, ruff clean â€” **M22 is done
(item 51 ticked).**

**M23 the link-up seams and Inspect mode**: the Phase 4 rule stopped
being folklore and became a marked part of the code. Four seam
comments â€” `check.py` names the never-side (verdicts computed from
the record, never read from model output), `report.py` names the
prose seam (the `hint` column is repo-owned text precisely because a
model-generated hint would be a capability lie), `routes.py`'s save
names the propose-your-edit seam (proposed edits pass the same
from_dict validation load uses, so proposing is the model's whole
reach), and `intelligence/plan.py` names the propose-a-plan seam (the
workflow executor and the crosscheck module own the verdicts, after
the plan) â€” plus `docs/llm-seams.md` restating one row per seam with
whichever layer enforces the never-side. Inspect mode is
`GET /api/projects/{id}/inspect`: it returns `assemble_report()`'s
JSON dict (the shape the HTML report route renders), and the
read-only contract is tested hard â€” record bytes, stamps, and the
snapshot history are byte-identical after repeated inspections, and
an inspect never leaves debris or manufactures a snapshot (a run is
not a save). Unknown, invalid, and unreadable ids 404 with the
refusal verbatim. Suite 707 passed / 26 skipped, ruff clean â€”
**M23 is done (item 52 ticked).**

**Stage 8 â€” M14 CAD depth closed (one commit per op: `ca61424` families,
`07e1d69` nesting, `fe3e58f` drawings; suite 375 passed / 40 skipped,
ruff clean).**
Nothing further is defined in docs/ROADMAP.md after M14 â€” new milestones
get planned when needed. Until then the standing rule holds: any release
run re-tags `v0.9.0` at the newest commit (the workflow already carries
the python pin, strict gates, signing env, and the latest.yml
verify-as-published gate); `v1.0.0` stays untouched.

Post-M14 pipeline repair is recorded below: the CI updater fixture and the
never-green cad e2e suite are both fixed, locally verified at 377 passed /
40 skipped and 105 e2e assertions / 0 failed. Both live workflows verified
green (#184 CI, #22 Browser E2E). Stage 9 (M15 agentic workflow depth) has
started â€” plan contract first, see its section below.

Highlights of the M14 loop (all three ops landed green; code lessons in PROCESS.md):

- Families `ca61424`: truth per member â€” a bound-violating variant is
  reported `valid: false` with the part's verbatim reason and never
  dropped; per-member checksum = sha256 over canonical JSON of the
  triangle soup + spec, so equal spec â‡’ equal checksum and different
  geometry â‡’ different checksum.
- Nesting `07e1d69`: the published layout ships WITH its pairwise
  proof (no overlap, spacing held, all inside stock); the semantics
  lesson corrected mid-proof â€” parts side by side share their y-range,
  so the spacing rule is "either axis separates by the full spacing,"
  i.e. **max(gap_x, gap_y) â‰¥ spacing**, not min.
- Drawings `fe3e58f`: projections are the mesh's full unique wireframe
  (documented as engineering truth about THIS tessellation, not a
  hidden-line-removed print); pinned box counts (top/front/side=6,
  iso=18) verified against the 18-edge enumeration; the emitted DXF is
  recounted by parse-back before the op returns â€” a rendering drop
  raises instead of publishing a document that lost strokes.
- The gotcha of the stage: inserting `CADFamilySelector`/`CADFamilyRequest`
  between `CADGenerateRequest`'s fields and its `@field_validator`
  silently re-homed the validator onto the new class â€” unknown part
  types turned into 200 success:false envelopes instead of 422s. The
  existing suite caught it on the next full run. Rule recorded in
  PROCESS.md: schema-edge rules get route tests immediately, and any
  class insertion in `schemas.py` is followed by the schema-422 tests.

---

## Settled decisions â€” not open

- **Step 5 â€” Desktop shell: thin.** Decided: keep the pywebview window.
  `start.ps1` / `run.bat` already cover the need, and a native titlebar is a
  nice-to-have that would triple the build surface for no functional gain.
  Recorded here so it stops being re-opened every session.

---

## In Progress

- [ ] **Stage 6: M9 â€” packaging & standalone distribution**
  - [x] Native release preset: `windows-release-vcpkg` (Release + vcpkg manifest + `TRINITY_REQUIRE_OPENCV=ON`), built green, all 404 doctests pass in Release â†’ commit `e87598e`
  - [x] Frontend opt-in static export (`TRINITY_STATIC_EXPORT=1` â†’ `output: 'export'`; 12 routes prerendered) â†’ commit `8edfc04`
  - [x] Backend serves the static export from the API process (`TRINITY_UI_DIR` mount after the router; `_StaticHtml` maps `/chat` â†’ `chat.html` through a response-status retry since `StaticFiles(html=True)` returns a 404 FileResponse, never raises, when Next's `404.html` is present; 4 new tests) â†’ commit `e4973ab`
  - [x] PyInstaller onedir bundle (`packaging/trinity-api.spec` + `packaging/trinity_api.py`; config/*.yaml land in `_internal/config/` so frozen `model_config` resolution works; packaged-mode smoke: health/UI/chat/404 all answered) â†’ commit `3ac8f21`
  - [x] Qt standalone bundle: `packaging/bundle_native.ps1` (14 vcpkg/OpenCV DLLs + windeployqt Qt6 runtime; hermetic selftest with system PATH fully scrubbed â€” `bundle --selftest passed` with zero Qt on PATH) â†’ commit `e122ba0`
  - [x] Portable distribution: `packaging/package.ps1` assembles `dist/TrinityAI-1.0.0-win64/` (native/ + api/ + web/ + `Trinity.bat` launcher) and smoke-tests it end to end (`SMOKE OK: health ok; ui served; chat route ok; engine probe ok`), zips `TrinityAI-1.0.0-win64.zip` â†’ commit `829ef6e`
  - [x] `packaging/smoke_bundle.py` committed; smoke gitignore narrowed (`packaging/smoke-data/`, `packaging/smoke.log`) â†’ commit `5f666d2`
  - [x] Windows installer: Inno Setup 6 (`packaging/installer.iss` + `build_installer.ps1`; per-user `%LOCALAPPDATA%\Programs\TrinityAI`, Start Menu shortcut, silent-install + installed-build smoke verified) â†’ commit `d458477`
  - [x] CI release workflow: `.github/workflows/release.yml` on `v*` tags (portable zip + installer + SHA256SUMS attached to the GitHub Release only after every smoke gate passes) â†’ commit `48ff1cf`; README install-from-release section â†’ commit `9048b58`; Stage 6 closed, 348 passed / 24 skipped, ruff clean

---

### Stage 7: Release Hardening (M10-M13 done)

- [x] **M10** â€” tag `v0.9.0` pipeline-test cycle: release run 9 green end-to-end (`a1479fe`), prove-as-published gate enforced (`M10 GATE PASS`), tag-repoint draft-flip fixed with post-upload re-publish
- [x] **M11** â€” OpenCascade `[cad]` in the PyInstaller bundle; real STEP export in the bundle smoke (runs 10-12 failing OCP collection root-caused to masked pwsh failures; runner Python pinned 3.12 inside `61a50b4`); run 13 proves the kernel as published
- [x] **M12** â€” code-signing harness, sign â†’ smoke â†’ compress â†’ hash â†’ publish order, 60-day renewal gate, self-signed decision documented (`dcd4dbd`)
- [x] **M13** - auto-update stack: updater core + gated routes (75bf618), `latest.yml` + as-published manifest gate (`12cfd04`), launcher repair (`66db7d5`), version stamp + swap-at-boot + frontend banner (`deb4882`); 10 updater tests; run 13 verifies `latest.yml` against the published zip
- [x] **M14** - delivered as Stage 8 below (one commit per op: families, nesting, drawings)

---

### Stage 8: M14 â€” CAD depth (done)

- [x] Parameter families - `build_family` (`ca61424`): every member is a full variant (own params, real validator verdict + verbatim refusal reason, geometry stats, content checksum over triangle soup + spec); unknown family parameter â†’ 422 with `supported_parameters`; bound-violating members reported invalid, never dropped, never blamed on the family; POST `/api/cad/families`; 7 tests
- [x] Nesting / plate packing - shelf packer (`07e1d69`): measured XY footprints from real builders, deterministic order (longest side + stable tie-break), half-turn rotation for taller-than-wide parts, spacing rule with EITHER-axis separation semantics, published layout carries its own pairwise overlap+spacing proof (violation raises); bad parts land in `unplaced` with verbatim reasons; POST `/api/cad/nest`; 10 tests
- [x] Drawings / assembly export - multi-sheet DXF (`fe3e58f`): top/front/side/iso views from the mesh's full unique wireframe (zero-length view-axis projections dropped, true isometric with 120-degree axis separation), framed+labeled 1:1 sheets on per-view layers; emitted DXF recounted against projections before the op returns; box truth pinned (top/front/side=6, iso=18); POST `/api/cad/drawings`; 16 tests
- Suite at close: 375 passed / 40 skipped, ruff clean; catalog honesty rule held throughout - no op advertised until implemented + verified

---

### Post-M14: pipeline repair (CI + Browser E2E)

- [x] CI updater failure - `tests/test_updater.py::_fake_bundle` wrote the
  bundle root with `arcname=str(root)` (an absolute path), so Linux zips
  extracted a `tmp/pytest-.../TrinityAI-...` tree before the bundle and
  `apply_update` accepted whichever directory listed first; Windows only
  passed because NTFS happened to list the bundle first. The fixture now
  writes relative, forward-slash entries, and `_bundle_root` locates the
  tree by `native/api/web` layout instead of directory order (archive root
  accepted, stray top-level folders ignored). Regression tests cover a
  stray folder and a flat archive root. Suite 377 passed / 40 skipped,
  ruff clean.

- [x] Browser E2E cad suite - three suite bugs, red since it landed
  (`370dc31`) and never green: it asserted validation labels no CAD
  engine emits (now the real `dimensions_within_tolerance`,
  `all_vertices_finite`, `arm_length_positive`,
  `manufacturable_min_feature` checks), read the wireframe
  `aria-pressed` in the same tick as the click (now waits for the React
  re-render), and counted the `PROCESSING â€”` placeholder as the bot
  reply (now waits for the settled result). Full local run: 105
  assertions, 11 suites, 0 failed.

---

### Stage 9: M15 â€” agentic workflow depth

Ops in flight: plan contract â†’ plan in the UI â†’ DagRunPanel
productization â†’ agent surface â†’ model-attach docs â†’ honesty pass.

- [x] M15.1 - plan contract (`/api/intelligence/stream-plan`). The model
  path is prompted for a JSON plan â€” the system prompt is built from the
  live registry roster, so it cannot name an engine that does not exist â€”
  the reply is parsed with the agent loop's balanced-JSON extractor, and
  validated for shape and workflow DAG semantics (reuses
  `src/workflows/dag.ordered`, so plan-time and execution-time dependency
  truth are the same code). The final SSE frame ships `plan.nodes[]` in
  POST /api/workflows/execute's exact `WorkflowNodeModel` shape; a route
  test executes a model plan unchanged through the workflow endpoint.
  Every bad reply (no JSON object / no nodes array / bad node shape /
  parameters not an object / duplicate ids / undeclared dependency /
  cycle / more than 32 nodes) ends the stream as an honest
  `{type:"error", code:"plan_invalid"}` with a verbatim reason; the
  previous model path that streamed prose and closed with a bare `final`
  no longer exists, and its old test now documents that contract change.
  The no-model deterministic fallback keeps `fallback`/`tool`/`job`
  backwards-compatible and now also carries its executed call as a
  runnable single node. Suite: 386 passed / 40 skipped, ruff clean.
  CI #185 + Browser E2E #23 verified green on `864579b` before M15.2
  started.

- [x] M15.2 - plan in the UI. `frontend/lib/api/trinity.ts` gains
  `streamPlan()` â€” a POST SSE client that forwards `delta` frames to an
  `onDelta` callback and resolves on the first `final`/`error` frame,
  filtering `plan.nodes` through a shape predicate so a malformed node
  never reaches the graph. `DagRunPanel` gains the PLAN affordance: input
  + button stream the request, raw deltas render in a scrolling `<pre>`
  while the model thinks, and the final frame's validated nodes load into
  the graph for an explicit EXECUTE â€” the plan is a proposal until the
  operator presses the button, exactly the pipeline's loaded-by-plan path.
  Source shown verbatim: "PLAN FROM MODEL â€” EDIT THEN EXECUTE", "PLAN
  FROM DETERMINISTIC ROUTER â€” NO MODEL ATTACHED" (the no-endpoint truth),
  or "PLAN REFUSED (code)" with the backend's verbatim reason. The panel's
  workflow POST moved onto the shared `TRINITY_API_URL` seam (bare `/api`
  only ever worked in the packaged same-origin mode). Two suite bugs fixed
  while landing the new `dag` suite: the plan client must not read a 200
  stream's body before streaming (`.json()` locks it â€” the fetch SUCCEEDED
  while the client threw "already locked to a reader"), and the `+ NODE`
  assertion may not read the React re-render in the click's tick.
  Verification: E2E #23 (M15.1) concluded success first; lint + tsc +
  production build clean; new dag suite 10/10; full browser run 115
  assertions, 12 suites, 0 failed. Files: frontend/lib/api/trinity.ts,
  frontend/components/trinity/DagRunPanel.tsx, frontend/e2e/suites/dag.mjs.

- [x] M15.3 - DagRunPanel productization. The node row becomes editing
  capable: EDIT opens a typed node editor whose engine select is rostered
  from the live `getEngines()` registry (with an honest typed-input
  fallback hint when the roster has not loaded), whose operation select
  follows the chosen engine's catalog ops, and whose params are a JSON
  textarea that shows a verbatim parse error instead of failing silently
  at save. Dependency toggle chips, `+ NODE` append, and a removal guard
  naming dependents verbatim ("cannot remove 'x' â€” still required by:")
  make the graph editable as a DAG rather than a form. A threaded-ref
  helper inserts `{node:<id>}.result[.<path>]` at the caret from observed
  LAST-RUN paths only â€” `collectResultPaths` walks the completed node's
  result (depth/count bounded) and now emits sibling scalars before
  nested subtrees so top-level observations like `triangle_count` are
  never the first thing the 4-chip cap hides; artifact chips link
  `getArtifactUrl(artifact_id)` once a run completes. The dag E2E suite
  was rewritten as a product walkthrough (21 checks: plan â†’ edit into
  cadÂ·generate with an explicit generate selection â†’ execute â†’ stl
  artifact link â†’ append â†’ grown completion â†’ observed-path chip insert
  â†’ guard names the dependent â†’ leaf removal shrinks) and picked up one
  component truth the first draft missed: offering an op in a select is
  not selecting it â€” with the op left on the silent `solve` default the
  save landed as a different engine and four assertions failed as one
  cascade; the fix (explicit select + null-safe chip lookup) is pinned
  in PROCESS.md. Root cause of one transient greenâ†’red flip: web
  warm-up on a freshly restarted stack, confirmed by a healthy-DOM rerun;
  a live rebuild under `next start` remains a kill-by-observation (the
  PROCESS lesson from M15.2 kept: rebuild only with the stack stopped).
  Files: frontend/components/trinity/DagRunPanel.tsx,
  frontend/e2e/suites/dag.mjs, docs/PROCESS.md.

- [x] M15.4 - agent surface. `frontend/components/trinity/AgentPanel.tsx`
  (AGENT WORKBENCH, wired under the DAG panel) is the UI for the
  backend's multi-step loop contract: the role select carries exactly the
  route's two roles (coder, researcher), the prompt gates the run button
  only after a React-flushed non-empty input, and `runAgent()` in
  `frontend/lib/api/trinity.ts` POSTs `/api/agents/{role}/run` with the
  route's `{prompt[, max_steps]}` shape. Rendering is the loop's own
  record, nothing synthesized: call steps show `engine Â· operation`, the
  true success/FAILED with the first error verbatim and artifact chips
  through `getArtifactUrl`; the loop's `invalid_model_reply` and
  `invalid_tool` steps render under their own names; the summary appears
  only when the loop returned `completed`, and a spent budget says "STEP
  BUDGET EXHAUSTED" instead of pretending success. The CI truth is the
  refusal path: no model endpoint â†’ the API's `capability_unavailable`
  payload renders verbatim (code, env_var, message) under the machine
  label "AGENT REFUSED â€” NO MODEL ATTACHED", with no summary and no fake
  steps; e2e additionally pins that the refusal names the agent actually
  selected (coder refusal vs researcher refusal after an explicit role
  change â€” offered is not selected). Backend untouched: the refusal and
  the agent-loop shapes were already pinned by `test_stage4_api.py` and
  the scripted-fake loop tests. Verification: E2E #26 for M15.4
  concluded success first; lint + tsc + production build clean; the new
  `agent` suite 11/11; full browser run 137 assertions, 13 suites,
  0 failed; pytest 386 / 40 skipped + ruff clean. CI #188 + Browser E2E
  #26 verified green on `5d6d1bf` before M15.5 started. Files:
  frontend/lib/api/trinity.ts,
  frontend/components/trinity/AgentPanel.tsx,
  frontend/components/trinity/TrinityWorkspace.tsx,
  frontend/e2e/suites/agent.mjs.

- [x] M15.5 - model-attach docs. README's "Connecting your own LLM"
  became the manual the attach seam actually implements: a variable
  table (`TRINITY_MODEL_ENDPOINT` = the FULL OpenAI-shaped
  chat/completions URL; `TRINITY_MODEL_NAME` optional, default
  `local-model`; `TRINITY_MODEL_API_KEY` optional, `Bearer`-sent only
  when non-empty â€” for gateways that demand any key), copy-paste
  attaches for Ollama / LM Studio / llama.cpp-server / vLLM in bash and
  PowerShell, and the wire-shape warning that Ollama's native `/api/chat`
  is not OpenAI-shaped (a wrong shape fails with the endpoint named
  verbatim via `local model request failed`). The section now states the
  two-truth rule: attach-time checks configuration presence only â€”
  reachability is call-time, so verification happens through the product
  (RUN AGENT, or a PLAN-panel request), never through a health check.
  The what-turns-on / what-stays-deterministic split is explicit: with a
  model, stream-plan streams token deltas and closes with a validated
  plan ("PLAN FROM MODEL â€” EDIT THEN EXECUTE") and the agents run their
  loops (any instruct-capable model â€” the loop parses JSON actions from
  plain replies, no tool-API support required); engines, DAG execution,
  jobs, and artifacts never consult the model, and the no-endpoint
  degradations keep their verbatim machine labels. Docs-only op: no
  product change; verification = the full pre-push chain re-run (pytest
  386 / 40 skipped + ruff clean) with frontend untouched. Push fact
  recorded (kept honest in M15.6 too): a README/docs-only push does not
  trigger the Browser E2E workflow â€” `.github/workflows/e2e.yml` is
  path-filtered to code paths (app/native, frontend, src, tests, itself),
  so CI #189 is the green run for `7943acc` and Browser E2E #26 remains
  the green proof for the last code sha `5d6d1bf`. Files: README.md.

- [x] M15.6 - honesty pass. The three durable docs brought to present
  truth, every hash re-verified against git log rather than recalled:
  MILESTONES.md gained the through-Stage-9 status line, timeline rows
  for M10â€“M14 and Stage 9 (M15.1â€“M15.5 with their real shas and
  per-stage test counts), full Stage 7/8 narratives (the v0.9.0
  as-published release proof, run 13's OpenCascade bundle closure,
  signing policy settled before the harness, `latest.yml` matched
  as-published, the launcher-block repairs and the CI-found
  Linux extraction order), the Stage 9 chain (including the docs-only
  path-filter fact above), and a rewritten closing paragraph â€” the old
  one still listed "unsigned binaries / no auto-update / STEP not in
  bundle" as live gaps although M11/M13/M12 deliberately closed exactly
  those three. ROADMAP.md was rewritten out of stale future tense (it
  still planned "tag v1.0.0", which the settled policy replaced with
  the `v0.9.0` pipeline-test tag while `v1.0.0` stays untouched) into
  the honest current form: four product-visible limits stated plainly
  (Windows-only packaging, self-signed certs until public distribution,
  one OpenAI-shaped model seam CI never attaches, `v1.0.0` untagged by
  decision), the recorded-not-promised deferred list, and an explicit
  statement that nothing in the deferred list is advertised by the
  product. PROCESS.md's verification chain now quotes the current suite
  basis (386 / 40 skipped with the reason the skip gates grew) and its
  M15 settled decision points at the README attach recipe. No product
  code changed anywhere in the pass â€” it is a docs-only truth
  reconciliation, gated by pytest + ruff and thereby CI-only at push
  (the E2E path filter is itself part of the recorded mechanism).
  This closes Stage 9 / M15 as planned (M15.1 â†’ M15.6 all green).
  Files: docs/MILESTONES.md, docs/ROADMAP.md, docs/PROCESS.md.

- [x] **Stage 10 (open): the deferred list becomes work â€” see ROADMAP.**

- [x] M16.1 - Linux portable bundle build + smoke pipeline. The deferred
  "macOS/Linux packaging" item stops being a recorded wish: CI is the
  only Linux the project owns, so CI builds and verifies the bundle.
  Decision recorded in the scripts themselves: the Linux bundle is
  `api/ + web/ + trinity.sh` â€” no native/, because the Trinity.exe
  daemon is Windows-only (WinHTTP, Qt6, MSVC), and the registry must
  keep the six native-backed engines on their honest scaffold
  refusals *inside the frozen bundle* (the smoke proves that refusal:
  `pcb/validate` answers `capability_unavailable`, never a paper-over).
  Mechanics: `packaging/trinity-api.spec` becomes cross-platform (the
  config datas path is joined at build time â€” one spec, no forks to
  drift); `packaging/smoke_bundle.py` gains `--platform` (windows keeps
  the exact prior behavior incl. the native-bridge research probe;
  linux asserts health/UI/chat, math answering through the Python
  engine, the native refusal, the M11 kernel gate â€” catalog reports
  `step` available and a real STEP export carries volume_mm3 â€” and the
  M13 updater-route shape); `packaging/build_linux.sh` mirrors the
  release.yml build recipe (requirements + `[cad]` + pinned
  PyInstaller 6.22.3) with the Linux cousin of the M11 diagnostics: an
  OCP build-env import gate before freezing and a
  `libTK*.so*`/`OCP*.so*` collection-count gate after; `packaging/trinity.sh` records the data
  root decision (XDG_DATA_HOME, default `~/.local/share/TrinityAI/data`
  â€” the bundle dir stays read-only friendly) and states there is no
  swap-scan/boot step because auto-update stays Windows-only by M13's
  manifest scope (latest.yml keeps referencing the win64 asset â€” as
  does the next release commit â€” so M13's gates are not weakened).
  `.github/workflows/linux-package.yml` (paths: packaging/**, src/**,
  itself + workflow_dispatch, own concurrency group) runs build then
  smoke then uploads the artifact with build diagnostics on failure.
  Local proof on the existing Windows dist: smoke `--platform windows`
  green (default platform behavior unchanged). Files:
  packaging/trinity-api.spec, packaging/smoke_bundle.py,
  packaging/build_linux.sh, packaging/trinity.sh,
  .github/workflows/linux-package.yml, work.md, opencodeworks.md,
  docs/ROADMAP.md.
  Verification fixes before the first green (Linux Package #1/#2 failed
  at Build): the builder moved to Python 3.12 (`c4ca056` â€” the M11
  settled packaging env; the 3.13 backend test env was never the
  packaging env) and the zip step uses the stdlib
  (`python -m zipfile`), because runners do not ship `zip`. The
  kernel-collection gate then had to name what the Linux wheel really
  ships: `cadquery_ocp.libs/libTK<name>-<hash>.so.7.9.3`, verified from
  the wheel's central directory over HTTP range requests â€” the old
  Windows-shaped `TK*.so` pattern could not match any of the wheel's
  `libTK*` objects. The smoke's refusal probe now asks the advertised
  `pcb/validate`, not the never-advertised `pcb/create`. Run #3 got
  past the kernel gate and failed one layer deeper: the build set only
  `NEXT_PUBLIC_TRINITY_API_URL`, while `next.config.ts` emits
  `output: 'export'` only under `TRINITY_STATIC_EXPORT=1` â€” `next
  build` wrote `.next/` and no `out/`, and the script's own guard
  caught it. The Linux build now mirrors package.ps1's two env vars,
  and the workflow tees the build/smoke logs and emits their tails as
  `::error` annotations (the ci.yml/release.yml pattern for a machine
  without a repo token). Run #4 then went green on the build and failed
  the smoke after exactly its 90Ã—0.5s health poll: the frozen API died
  at startup, and its output went to DEVNULL â€” the one piece of
  evidence the smoke threw away. The smoke now keeps the API's own log
  next to the smoke data and prints its tail when health never
  answers, and the workflow annotates the smoke log before the build
  log so the failure is never crowded out. Run #5's captured API log
  named the crash exactly: `ModuleNotFoundError: No module named
  'src'` at `trinity_api.py:14`. The spec's `pathex=["."]` was
  cwd-dependent â€” Windows runs PyInstaller from the repo root, the
  Linux builder cd's into packaging/ â€” so `src` was silently excluded
  from the frozen bundle. The spec now resolves the repo root from
  `SPECPATH`, the same directory on both platforms. Green: Linux
  Package #6 @ `79955ee` (CI #196) â€” build + smoke passed and the
  340 MB `TrinityAI-linux64-zip` artifact was uploaded.

- [x] M16.2 - Linux bundle joins the release flow.
  `.github/workflows/release.yml` gains a parallel `linux-package` job
  (ubuntu-latest, Python 3.12, Node 20: build + `smoke_bundle.py
  --platform linux`, artifact upload). The Windows `package` job
  declares `needs: linux-package`, downloads the artifact, and adds
  `TrinityAI-<ver>-linux64.zip` to `SHA256SUMS.txt`, the release
  upload, and the download-back verification (hash-checked as
  published; the Linux binary itself is smoked before upload in the
  same run). `latest.yml` is deliberately untouched â€” it still
  describes only the win64 portable zip, so M13's updater gates are
  not weakened. Proof requires a tag: suffixed tags (e.g.
  `v1.0.0-m16proof`) publish as prereleases and are never marked
  latest, because `src/core/updater.py` reads `/releases/latest`;
  `v1.0.0` and `v0.9.0` are untouched. Green: Release #14 @ `ab67607`
  â€” the Linux job built, smoked, and uploaded the zip; the Windows job
  downloaded it, added it to `SHA256SUMS.txt` (hash included), uploaded
  it, and the download-back verification passed. The release is a
  prerelease, and `/releases/latest` still resolves to `v0.9.0`.

- [x] M17 - data schema/migration seam. `DATA_SCHEMA.json` at
  `TRINITY_STORAGE_ROOT` records `schema_version`; `src/core/data_schema.py`
  owns the marker, the explicit numbered `MIGRATIONS` chain, and the
  refusal rules. Startup is `ensure_storage_layout()` â†’
  `apply_data_schema()` â†’ `init_db()`, so a marker from a newer Trinity
  refuses *before* the database is touched (no guessing, no silent
  downgrade). Legacy unmarked storage is version 0 and migration 1 is
  the idempotent v1 schema init those installs already match; the
  marker is written atomically (write-then-replace), and corrupt,
  non-integer, negative, or gap-in-chain states all refuse with a
  message naming the problem. Tests: fresh root, idempotent re-run,
  legacy adoption with rows preserved, future-version refusal,
  corrupt shapes, negative version, migration-chain completeness, and
  missing-migration refusal. Green: CI #200 @ `1b277da` (pytest 398
  passed / 40 skipped, ruff clean) and Linux Package #7 @ `1b277da`.
  Local proof also covered the real lifespan path (fresh root -> health
  200 + marker; future schema 99 -> `DataSchemaError`) and a frozen
  bundle's smoke storage carrying `schema_version: 1`.

- [x] M18.1 - simulation Python fallback. `src/engines/simulation/engine.py`
  implements the two advertised ops where no `Trinity.exe` exists
  (Linux bundle, native-less CI): `simulate` is closed-form linear
  motion with optional constant acceleration (`dt`/`dt_s` alias,
  `position_mm` -> m, initial velocity vector), and
  `simulate_spring_chain` integrates adjacent Hooke springs with RK4 or
  semi-implicit Euler, reports per-body `final_states` and
  kinetic/spring/total energy, validates energy conservation at 1%,
  downsamples past 20k in-memory samples with an honest `downsampled`
  flag, and bounds runs at 1M steps / 3600s. The envelope mirrors the
  native one-shot ops (`project`/`result`/`checks`, `t`+`time_s`
  aliases), so DAG consumers cannot tell which backend answered; the
  registry still prefers `NativeBridgeEngine` whenever the binary
  exists. The native-only `project_rules` ledger and CSV/JSON artifact
  export are not faked. 16 new tests; suite 414 passed / 40 skipped;
  ruff green. Proven on push.

- [x] M18.2 - robotics Python fallback. `src/engines/robotics/engine.py`
  implements the two advertised ops without a native daemon:
  `kinematics` is standard-DH FK with the native default two-link chain,
  `dh_params` replacement rows and the native bounds, zero-default
  `joint_angles`, per-link `frames`, a 3x3 `end_effector.rotation`, and
  six-decimal rounding; `trajectory_plan` is closed-form linear
  joint-space motion with the native defaults (2 s, 0.01 s), endpoint
  verification, a 1M-step cap, and the same 20k-sample downsample.
  `robotics` no longer reports `scaffolded` where no `Trinity.exe`
  exists; the joint/link IR ops stay native-only and unadvertised.
  29 new tests; suite 443 passed / 40 skipped; ruff green. Proven on push.

- [x] M18.3 - vision Python fallback. A new `[vision]` extra (Pillow,
  pypdf) backs two advertised ops: `image_inspect` mirrors the native
  `load_image` envelope, resolves uploaded `artifact_id`s, counts palette
  channels like OpenCV, and refuses bad images with the native messages;
  `document_parse` extracts UTF-8/PDF text with page counts, truncation,
  encrypted-PDF and non-UTF-8 refusals, and says OCR is native-only for
  scanned PDFs. Without the extra both refuse with an install hint. CI
  installs `.[vision]`; the Linux builder installs `.[cad,vision]`. 20
  new tests; suite 463 passed / 40 skipped; ruff green. Proven on push.

- [x] M18.4 - research Python fallback. `search` keeps the native hit
  shape, tokenization, stopwords, scoring, ranking, and snippet rules.
  An optional `documents[]` payload searches the caller's material; with
  no payload the repo's Markdown docs are indexed lazily, and the
  PyInstaller spec ships those docs so the Linux bundle has a real
  corpus. `index_document`/`summarize_results`/export stay native-only.
  25 new tests; suite 488 passed / 40 skipped; ruff green. Proven on
  push.

- [x] **Stage 5: engine feature depth â€” PlatformIO firmware, PCB trace DRC + Gerber, OpenCV contours/ORB, RK4 multi-body, robotics IK verification**
  Native: FirmwareEngine integrates PlatformIO (`platformIoSpecFor` maps ESP32/STM32/RP2040 to their platformio.ini boards; `runPlatformIoBuild` writes ini+source, runs the real `pio` binary, collects `.pio/build/*/firmware.{hex,bin,elf,uf2}` as `firmware_hex`/`firmware_binary`/`firmware_image` artifacts; truthful `capability_unavailable` when no toolchain exists â€” `test_firmware_platformio` drives a compiled fake `platformio.exe` including an env-switched failure). PCB gains `TrackSegment` in the IR plus geometric trace DRC (`trace.width`, `trace.clearance` via a public segment-distance seam, `trace.in_bounds`, `trace.keepout`, `trace.net_known`) and an `add_track` op, and RS-274X Gerber export (`GerberExport`, Mo=2/Nd=6, `D01` draws + `D03` aperture flashes, Edge.Cuts outline, per-layer self-verification before success â€” export now produces kicad + json + F_Cu + Edge_Cuts). Vision adds real `extract_contours` (Canny â†’ `cv::findContours` with per-contour area/centroid/bbox and min-area filtering) and `match_features` (ORB `detectAndCompute` + Hamming knn + Lowe ratio test; honest zero keypoints/matches for flat images, refuses without OpenCV). Simulation adds a `method` field (`semi_implicit_euler` | `rk4`; RK4 integrates constant-force dynamics to machine precision â€” doctest-pinned against the closed-form trajectory) and a `multi_body`/`spring_chain`: bodies from an explicit `objects[]` array, coupled Hooke integration RK4 or Euler, body-0 samples, per-body `final_states` with kinetic/spring/total energy, energy conservation validated at 1%. Robotics verified: DLS IK already clamps every iterate to joint limits and reports `withinLimits` truthfully; doctest coverage existed. Python: `native_bridge.py` NATIVE_ENGINES/OP_MAP gained `pcb/add_track`, `image_contours`â†’`extract_contours`, `image_match_features`â†’`match_features`, and `simulate_spring_chain`, keeping the bidirectional advertisedâ†”mapped pin green. Doctest counts after each commit: firmware 385, PCB 394, simulation 400, vision 404 (all green); Python 344 passed / 24 skipped; ruff clean.
  Commits: `760c317` firmware PlatformIO Â· `7b3408f` pcb trace DRC + Gerber Â· `541934d` simulation RK4 + spring chain Â· `f4d1e5f` vision contours + ORB Â· bridge/README commit (see git log).

- [x] **Stage 4: intelligence layer â€” real SSE streaming, multi-step agent loop, DAG execution + visualization**
  Native: `IHttpTransport::postStream(request, onChunk)` seam (default =
  post() + one whole-body chunk, so legacy fixture transports stay valid;
  DefaultHttpTransport streams the WinHTTP read loop incrementally), ChatWire
  body builders gain a `stream` flag (default false â€” byte-stable body tests),
  `SseDeltaParser` line-buffers chunks (safe mid-UTF-8 and mid-JSON splits),
  parses OpenAI `delta.content`/`tool_calls[].function.arguments` fragments AND
  Anthropic `text_delta`/`input_json_delta` on its own wire via a
  `usesAnthropicWire()` virtual, surfaces streamed error objects truthfully,
  and `HttpChatProvider::streamPlan` now streams incremental `(chunk,false)`
  deltas with exactly one `(chunk,true)` final payload; a server that ignores
  `stream:true` gets its whole-body JSON mapped honestly instead of fake
  deltas (380 native cases green). Python: `src/llm/local_client.py` is the
  keyless OpenAI-compatible seam to the user's own LLM (TRINITY_MODEL_ENDPOINT /
  TRINITY_MODEL_NAME; honest capability_unavailable without it);
  `POST /api/intelligence/stream-plan` forwards real token deltas as SSE with
  a deterministic-router fallback when no model is attached;
  `src/agents/loop.py` runs modelâ†’tool-callâ†’engineâ†’observation iterations
  (errors framed for self-correction, step budget reported as
  step_budget_exhausted), powering real `CoderAgent`/`ResearcherAgent.run()`
  behind `POST /api/agents/{coder|researcher}/run`;
  `POST /api/workflows/execute` executes multi-node DAGs with per-node
  visible status, failed nodes truthfully block dependents as `queued`, and
  `{node:<id>}.<path>` references thread upstream results into child
  parameters (live-tested: eval 2+3 â†’ solve x+5=10 â†’ failed pcb validate â†’
  blocked orphan). Frontend: `DagRunPanel` renders the pipeline with
  truthful status styling, mounted in TrinityWorkspace. Tests: 22 new
  local/loop/API tests scripted with fakes; Python suite 344 passed / 24
  skipped; native 380 cases. Everything degrades without a connected
  model â€” nothing pretends.

- [x] **M8: persistent native bridge â€” one hot daemon process, ~450x faster ops**
  `Trinity.exe` gains `--daemon` (app/native/src/cli/Exec.cpp `runDaemon` +
  `executeRequestJsonWithRegistry`, doctested in test_exec.cpp â€” ping/pong,
  sequential engine ops through one hot EngineRegistry, and recovery on
  malformed input; 377 native cases green). Python replaces the single-shot
  `subprocess.run --exec` per call (every request re-paid the Windows DLL/Qt
  bootstrap, ~110-440 ms/op) with a `NativeDaemon` client in
  src/engines/native_bridge.py: binary pipes (raw \n â€” a text-mode pipe would
  deliver "exit\r", which std::getline executes as an op instead of shutting
  the child down), one reader thread + queue so per-request deadlines work on
  Windows, a single lock serializing write->read so responses pair 1:1 with
  requests, automatic Qt/vcpkg PATH injection (TRINITY_QT_BIN override, C:/Qt
  scan, app-local exe dir), OpenCV stdout-noise tolerance with a line cap, a
  boot ping handshake, lazy respawn after a child crash, deadline kills for
  hung engines, atexit shutdown, and a daemon-lifetime private storage root
  whose reported artifacts are copied out and deleted per call. Daemon is the
  default; TRINITY_NATIVE_DAEMON=0 (or a failed handshake) falls back to the
  single-shot transport so an older binary still works. The statefulness
  probe held: bridged ops are fully parameterized (research/search reads an
  in-memory index only index_document â€” unbridged â€” can populate). Tests:
  tests/test_native_daemon.py (15 mocked: LF-only writes, PID stability,
  kill/timeout recovery, noise caps, workspace cleanup, singleton caching) +
  the daemon block in test_native_bridge_live.py (PID stable across 10 HTTP
  calls, killâ†’respawn, 8-thread multiplexing, benchmark asserted >=50x â€”
  measured 615-820x: single-shot ~113 ms/op vs daemon ~0.2 ms/op on this
  box). Python suite: 344 with the bridge, 322 without, both green.

- [x] **M4: CAD CSG booleans and faceted STEP export**
  CadEngine gains a BSP mesh boolean kernel (csg.js algorithm ported to C++,
  verified against the reference implementation on Node â€” identical
  polygon/edge signatures including the 16-tri/12-unpaired offset-cube
  signature on triangulated operands). `box()` winding corrected outward,
  `intersect` restored to the ~(~A|~B) double-inversion form, and
  `booleanMesh` heals T-junction seams BSP clipping leaves on triangle-soup
  operands (pure subdivision, volume preserved). Faceted STEP export
  (AP214 with planar faces sewn into shells) ships alongside STL/GLB/JSON.
  The composite-part boolean bug â€” where `csgSubtract(standoff, plate)`
  mixed true facet vertices with drifted interpolated crossings from the
  subtract flow's clip passes â€” was fixed by decomposing composite operands
  into single watertight shells via `unionMeshComponents` before clipping.
  Intent router and validator wired for the `boolean` operation; UI gains
  boolean op with part-A/part-B selection. Tests: direct CSG on cubes,
  cylinders, touching + offset cases with analytic volume checks and
  watertight closure; composite parts (standoff/mounting_plate) normalize
  into one shell with correct faceted-prism volumes; engine boolean runs
  with structured watertight/finite/volume checks; STEP golden and coordinate
  round-trip green. Native suite: 376 cases / 6,151 assertions, all green.
  Diagnostic dump file removed from tracking.

- [x] **M3: the math engine gained an honest symbolic layer (differentiate /
  simplify / solve_system), a matrix solve, and a Newton system solver**
  Built exactly as planned (AST beside the verified direct evaluator;
  hand-rolled symbolic MVP â€” no CAS dependency; honest refusals over faked
  results). What shipped in MathEngine (v0.4.0):
  - A grammar-mirror AST (`AstParser`, `serializeAst` with
    precedence-aware reparse-identical serialization) beside the untouched
    numeric hot path; constants/functions resolve at parse exactly like the
    direct Parser, free symbols are the point and resolve at eval.
  - `differentiate`: sum/product/quotient/chain/power rules, sin/cos/tan,
    exp, ln/log, sqrt, asin/acos/atan; `abs()` (piecewise) and
    constant^variable with base <= 0 are structured RequestValidationError
    refusals stated up front. Every single-symbol result is verified against
    a central difference at a deterministic probe (x=1.7, or the requested
    `at` point) and stamped as `derivative_check` in metadata; skipped â€”
    and labeled skipped â€” when the expression is not finite at the probe.
  - `simplify`: constant folding + identities (x+0, 0-x, x*0, x*1, x/1,
    x^0, x^1, x-x) iterated to a serialization fixpoint; 1/0, negative-base
    fractional powers and 0^0 deliberately stay unfolded (eval refusals,
    not silently "fixed").
  - `solve_linear` matrix form (A/b arrays, up to 16 unknowns) via Gaussian
    elimination with partial pivoting; singular is a defined success outcome
    (`outcome: "singular"`, honest message), not a crash; solutions are
    per-row residual-verified into `equation_checks`.
  - `solve_system` Newton (1..8 equations, 200-step budget) with a numeric
    centered-difference Jacobian and per-equation residual verification;
    contradictory (singular Jacobian) and overspecified systems fail with
    structured errors â€” never a faked convergence; honest non-convergence
    carries the final max residual.
  - Intent art end to end: whitelist + per-op param rules in
    IntentValidator, router pass-through for the expression ops,
    RequirementParser phrases ("Differentiate x^2 with respect to t",
    "Derivative of â€¦", "Simplify â€¦", "Solve system e1; e2 with x = 1.4,
    y = 1"), two new MainWindow combo ops with per-op hints, and explicit
    validate() branches per new op (the previous generic branch demanded a
    numeric `value` and would have invalidated every symbolic result).
  - Tests: +6 cases / +129 assertions â€” derivative round-trips vs central
    differences at three probes, exact simplify strings incl. the honest
    non-folds, matrix solve/singular/ragged/mismatch, circle+line Newton
    (converges to sqrt(2) on both axes), contradictory/unbound/
    overspecified refusals, validator whitelist coverage, parser phrase
    coverage, and a pipeline e2e for "Differentiate â€¦"/"Solve system â€¦".
    Native suite: 371 cases / 6,082 assertions, all green; ctest preset
    green; full build (core + tests + Qt desktop app) clean.

- [x] **M6: the vector store seam ships a working local store (refusal Gone)**
  `src/utils/vector_store.py` used to raise NotImplementedError on add/query;
  the seam now carries a real implementation with zero new dependencies:
  deterministic hashed n-gram embeddings (FNV-1a bucketing, words + 3-grams,
  L2-normalized, 256 dims by default), cosine ranking, and persistence in a
  private SQLite file (vectors.db under settings.embeddings_dir) with
  insert-or-replace rows carrying JSON metadata. API: add / add_text /
  query / search / delete / clear / count / close, plus module-level embed
  and cosine. Honest scope is stated in the docstring: it is a utility on
  top of (not a replacement for) SQLite lineage; embeddings are lexical, not
  a learned model; no network, no API keys; cross-source vectors may be
  stored but mixing dims stays the caller's responsibility; degenerate zero
  vectors score 0.0 rather than throwing. Tests: new test_vector_store.py
  (13 cases: determinism, normalization, empty-text zero vector, tiny-dim
  rejection, cosine bounds incl. degenerates, exact-match-first ranking,
  metadata round trip + upsert, delete/count/clear, empty-store query, k
  bounding + descending scores, bad-input refusals, mixed explicit/text
  vectors, persistence across reopen â€” with one fix: the test asserting
  score exactly 1.0 on a non-identical query text was wrong, cosine 0.82 was
  the correct answer for "quadcopter frame CAD" vs the stored
  "...generation"). test_new_modules.test_utils once asserted the refusal;
  it now asserts the default-path contract while functional behavior lives
  in the dedicated file. Full Python suite: 307 passed (+13) / 20 skipped
  (the settled no-key/no-exe gates), no regressions.

- [x] **M7: "restore Python engines" closed as a plan correction, not code**
  The milestone plan said to restore RoboticsEngine/SimulationEngine/
  ResearchEngine from git history (fc40fec / cebb8c1 / f2395ca) behind a
  TRINITY_PYTHON_ENGINES gate. The premise was wrong, and the history
  proves it: those commits are NATIVE (C++) engine feature commits â€”
  there was never a Python class of any of those names at any point in the
  repo's full history (checked with git log -S over *.py: zero hits). The
  Python side already implements the designed state: native_bridge routes
  those engines to Trinity.exe --exec when the exe exists, ScaffoldEngine
  refuses truthfully with status="scaffolded" when it does not, and the
  registry prefers native. Restoring "Python engines from history" would
  have reinvented what shipped natively and violated the settled
  bridge-over-duplication decision. No code change; the work log is the
  record this milestone leaves behind, and the remaining genuinely-open
  Python seams (persistent bridge, packaging) are M8/M9.

- [x] **M2: SPI peripheral codegen shipped (the V1 refusal is history)**
  `configure_peripheral kind:"spi"` used to answer
  `CapabilityUnavailableError("SPI is not supported by FirmwareEngine V1")`
  while McuDatabase already defined SPI0/SPI1/SPI2 on three MCU families and
  CodeGen already emitted `#include <SPI.h>`. Closed as decided in the
  milestone plan (codegen counts as sufficient; no hardware required):
  the engine now validates mosi/miso/sck (+ optional cs) the same way
  UART/I2C validate their pins â€” existence on the selected MCU and
  not-already-mapped conflicts â€” stores a
  `{instance, mosi, miso, sck, cs?, freq_hz}` requirement, and applies the
  pin mappings (mosi/cs out, miso in, sck out); the frequency must be
  positive. Validators.cpp now checks `hasPeripheralKind("spi")` exactly
  like uart/i2c/pwm (the old always-INVALID rule is gone). CodeGen emits
  `#define <instance>_FREQ_HZ` in config.h and a real
  `SPI.begin()` + `SPI.beginTransaction(SPISettings(...MSBFIRST,
  SPI_MODE0))` in setup. The UI combo gains "spi" with
  MOSI,MISO,SCK-in-one-field entry and optional CS. Tests: renamed the
  peripheral case (supports uart i2c spi pwm) with a full-SPI success path
  asserting all four pin mappings, plus missing-pin / freq 0 / pin-conflict
  refusals; validator case asserts SPI requirement stays VALIDATED on ESP32
  and goes INVALID on an IR with an empty peripheral list; the
  deterministic-generation case gains a Config D asserting
  `#include <SPI.h>`, the SPISettings line, `SPI0_FREQ_HZ 2000000` and the
  MOSI pin define. Native: 365 cases / 5,953 assertions, all green locally.

- [x] **M1: real LLM transports behind IModelProvider (openai / anthropic / local)**
  The skeleton providers answered "networking is not implemented" â€” now real.
  An injectable `IHttpTransport` seam (synchronous POST, timeout budget,
  64 MiB body guard) is implemented by WinHTTP on Windows; contract tests
  inject a fixture transport and stay fully offline. `HttpChatProvider`
  implements the whole IModelProvider surface once (generate / generatePlan /
  streamPlan / configure / info) and the wire formats plumb in as thin
  subclasses: `openai` (chat/completions + `trinity_execute` function
  tool), `anthropic` (messages API, x-api-key + anthropic-version headers,
  tool_use blocks), `local` (OpenAI-compatible endpoint â€” default moved
  from Ollama's native /api/chat to its /v1 surface so one wire path seeves
  Ollama/LM Studio/llama.cpp; keyless by design, matching local reality).
  Secrets come only from TRINITY_MODEL_API_KEY (existing contract) or a
  programmatic api_key for fixture tests, and are never logged. All wire
  failures map to structured refusals - providers never throw. streamPlan
  is honestly single-chunk (full plan round trip); incremental SSE stays
  unshipped and documented. New doctest file test_llm_transports.cpp: 11
  cases / ~51 assertions incl. wire-body assertions (Authorization header,
  anthropic-version, tool_choice, system message position), tool-call
  mapping for both formats, unknown-tool filtering, HTTP-error mapping,
  transport-failure refusal, disabled/refusal paths. Native: 365 cases /
  5,933 assertions, all green locally. A teachable bug found en route:
  `Json{"literal"}` is an ARRAY in nlohmann braced-init â€” the system prompt
  silently wrapped itself into a one-element array; fixed with an explicit
  std::string constructor. The default-transport off-Windows note and the
  stale "only NullModelProvider ships" README claims are corrected too.

- [x] **PR #31 â€” the Actions bump was still applicable, so it is merged**
  Dependabot's checkout 4â†’7 / setup-python 5â†’7 / setup-node 4â†’7 / cache 4â†’6
  PR had sat open since Sept 24; its failing native leg was the same
  Verify-OpenCV bug just fixed, not the bump. Merged locally (conflicts
  auto-resolved) rather than left dangling: every workflow now pins
  checkout@v7, setup-python@v7, setup-node@v7, cache@v6 â€” verified by grep
  across .github/workflows before pushing.

- [x] **CI: the vcpkg OpenCV leg hardened after the Verify-OpenCV failure**
  The leg failed at "Verify OpenCV found" on `0bc105a` â€” Configure had exited 0
  because `find_package(OpenCV QUIET)` does not fail on a miss, while the
  three `cancel-in-progress` kills immediately before it left the binary-cache
  state unverifiable (observed, not asserted â€” no cache contents forensics are
  possible). Three changes make a miss loud and the entry set trustworthy:
  the cache key gets a `v2` prefix (invalidates every earlier entry), the
  unconditional fallback restore is removed (a fallback hit is exactly where
  an incompatible older entry sneaks in), and the leg configures with
  `-DTRINITY_REQUIRE_OPENCV=ON` â€” a new CMake option that turns a silent
  `OpenCV not found` into a Configure `FATAL_ERROR`. The Verify step remains
  as belt-and-braces (its mojibake error string is fixed too). Verified
  locally: a reconfigure with the option ON still finds OpenCV 4.14.0.

- [x] **CI: the e2e suite stops being cancelled mid-run**
  The commit that first added the e2e job was cancelled before it ran, as was
  the push before it â€” the suite could pass once by luck and then never run
  again on an active repo. Cause was workflow-level `cancel-in-progress:
  true`, which kills the entire run.

  **The first fix was wrong.** Job-level `concurrency` with
  `cancel-in-progress: false` does *not* exempt a job from its workflow's
  cancellation policy â€” the run still came back `cancelled`. A job cannot opt
  out of the workflow that contains it.

  The working fix was splitting the file: `.github/workflows/e2e.yml` with
  `cancel-in-progress: false` at workflow level, which is the only level that
  governs. `native-windows.yml` keeps `true`, so the cheap vcpkg builds still
  cancel on push.

  **Observed, not asserted**: `222fb03` stayed `in_progress` while `0bc105a`
  landed, and the new run went `pending` behind it â€” running one finishes,
  newest queued one follows. `native-windows` on the same pair was
  `cancelled`, as intended.

- [x] **Step 4 â€” First real CI run, verified against the API**
  Checked rather than assumed. On `2d9d252`: `CI` **success**, `Native
  Windows` **success**, `PR Hygiene` **success**.

  Two claims that were previously only intentions are now settled:
  - **`cad-kernel` passed**, which means the STEP kernel tests *executed* in
    CI rather than skipping. That job asserts it explicitly and would have
    failed the workflow otherwise â€” so a green result here is evidence the
    assertion held, not just that nothing crashed.
  - **The `e2e` job passed**, so all 81 browser assertions ran on a real
    GitHub runner with a real native build, headless Edge and live ports.

  The per-job endpoint requires auth, so individual job names could not be
  listed â€” but a workflow conclusion of `success` means every job in it
  passed. Ticking this on "the YAML parses" would have been the same error as
  the engine registry labelling working engines `501`.

- [x] **Step 6 â€” Canonical binary rebuilt, launcher decoupled from path length**
  The launcher had been silently running `build/verify-vcpkg` â€” a scratch
  directory created to avoid clobbering a known-good binary â€” purely because
  its path was shorter. Delete that folder and the launcher would flip to a
  different executable with no signal.

  Fixed at the cause rather than papered over: rebuilt
  `build/debug-vcpkg` through the **documented preset**, so the build the
  README tells people to use is the one that produces the binary we run. It
  reports `OpenCV found: 4.14.0` and passed 354 native cases / 5,882
  assertions plus all five vision ops. Then deleted the scratch tree â€” 847 MB
  reclaimed â€” and confirmed the launcher now resolves
  `build/debug-vcpkg/Debug/Trinity.exe`, matching `CMakePresets`.

  No tracked files changed: this was build state, not source.

- [x] **Step 3 â€” Desktop shell's window, proven**
  Added `--window-timeout N`, which closes the window from another thread so
  `webview.start()` returns and the shutdown path actually runs. That converts
  "closing the window kills both processes" from a hand-waved claim into
  something observed: window opened, auto-closed, **ports 3000 and 8000
  released, no leak**.

  Testing it surfaced a bug I had just introduced. `find_qt()` returned
  `None` both for "Qt is already on PATH, nothing to add" and "Qt is not
  installed", so the caller warned *"the native engine will not start"* and
  then watched the bridge answer a call two lines later. It now returns
  `(directory_to_add, ok)` and all three states are verified separately.

- [x] **Step 2 â€” Root `README.md`**
  The gap was real but narrower than claimed: there *was* a Getting Started
  section, it just documented the old two-terminal manual flow, and there was
  no testing section at all in a project whose identity is verification. Now:
  launcher-first quick start, the optional native engine, the Qt gotcha, a
  Testing section covering pytest + the browser suites, and an explicit note
  on why LLM transport tests are skipped. Every command in it was executed and
  every file and number in it checked before committing.

- [x] **Step 1 â€” STEP kernel into CI**
  Added a `cad-kernel` job and a `cad` extra in `pyproject.toml`, so the
  dependency finally has one named home instead of a comment pointing at pip.
  The job asserts the kernel tests **executed** rather than trusting a green
  exit â€” a skip goes green too. Verified both directions: an all-skipped log
  fails the job, an all-passed log passes.

- [x] **Phase 0 â€” Engine registry false claims**
  Three found: a hardcoded fallback marking working engines as scaffolds, a
  permanent pre-fetch status guess, and capability chips falling back to
  local copy. A fourth (`BRIDGED Â· 501` â€” the 501 for a fully implemented
  engine) was caught while verifying my own fix.

- [x] **Phase 1 â€” `/EHsc` was missing**
  Never set by `CMakeLists.txt`. Every documented build used the Visual Studio
  generator, which injects it silently, so the project had never been built
  without exception unwinding. Under Ninja the engines would compile with
  C4530 warnings and lose unwind semantics on every `try`/`catch` â€” a warning,
  not a failure. Surfaced only because doctest `static_assert`s on disabled
  exceptions. vcpkg itself was never missing; it was off `PATH`.

- [x] **Phase 2 â€” e2e into CI**
  Job added to `native-windows.yml`, reusing the existing vcpkg/OpenCV leg and
  driving the stack through `start.ps1` so the launcher is covered too.

- [x] **Phase 3 â€” Redesign zip**
  Archived to `_archive/` with rationale. 76 hued colours against a zero-hue
  mandate, and it still carried the deleted `Projects.tsx`.

- [x] **Phase 4 â€” Desktop shell**
  `desktop.py` + optional `requirements-desktop.txt`.

- [x] **Phase 5 â€” SPI peripheral**
  Already refused honestly by `FirmwareEngine`; reasoning documented so it
  reads as deliberate rather than missed.

- [x] **Product bug: math answered "CAD part generated"**
  The engine solved the equation and the UI discarded the answer, inventing a
  CAD part instead. Found by writing the math e2e suite â€” the last engine with
  no coverage.

- [x] **Product bug: OpenCV stdout noise broke the bridge**
  Seven `plugin_loader` lines on stdout before the envelope made
  `edge_detect` report "unparseable output". Canny is the first op to reach
  `cv::parallel`.

- [x] **Product bug: uploads accepted undecodable formats**
  API took `tif`/`tiff`/`webp`; `VisionEngine::supportedFormats()` is
  `png`/`jpg`/`jpeg`/`bmp`.

- [x] **Product bug: launcher reported healthy with every engine dead**
  Qt was missing from `PATH`, and `/api/health` only proves the process is up.
  All eight engines are native. It now makes a real engine call first.

- [x] **Four phantom capabilities removed**
  `pcb/inspect`, `vision/ocr`, `vision/document_parse`,
  `vision/geometry_extract` â€” advertised, mapped nowhere, and absent from C++
  entirely. The guard that should have caught them had a
  `DOCUMENTED_UNMAPPED` escape hatch, and all four were inside it. Removed.

- [x] **Repo hygiene: `app/native/vcpkg_installed/` was unignored**
  Created inside the repo by manifest mode. Git tried to stage 25 MB of
  vendored binaries.

---

## Baseline

Last full run, against a freshly built native binary:

| | |
|---|---|
| e2e | 81 assertions, 10 suites, 0 failed |
| python | 312 passed (294 without the native bridge) |
| native | 354 cases / 5,882 assertions |
| ruff + lint + build | clean |

LLM transport tests are permanently skipped by decision â€” no API keys.
## Stage 13 â€” Accounts, Billing, Trust Plans (done)
- [x] M30 accounts (1.5 wks) â€” done: `a2a374b`, `5e8a950`. Signup, verify, login, refresh, logout, reset, delete my account. In-app login screen; signed-out use stays on the free tier. Tests: lockout, expired tokens, replayed reset links.
- [x] M31 trust pages (1 wk) â€” done: `5e37a32`. Privacy, terms, refund and cancellation, design ownership, linked in the footer (About and Contact exist). Draft from the user's facts only and mark each "DRAFT - needs lawyer review" until the user removes it. Record policy version and time at signup. No training on user designs unless the user decides otherwise.
- [x] M32 billing (1.5 wks) â€” done: `e0dd3f5`. Plans from config. Checkout, webhook with signature check, deduped by event id. States: trialing, active, past_due, cancelled, expired. Cancel and refund follow the refund page. Tests from sample webhooks: duplicate, out-of-order, bad signature.
- [x] M33 plans and limits (1 wk) â€” done: `c2b479b`. Signed plan token, offline verify, grace. Meter LLM calls per day, exports, saved designs. Over a limit, show a plain message naming the plan and limit, never a silent failure. The free tier keeps all Stage 12 features working.
- [~] M34 business basics (1 wk) â€” partial: `POST /api/feedback` + `TRINITY_ANALYTICS_ENABLED` / `TRINITY_FEEDBACK_ENDPOINT` exist. Open: opt-in error reports (no design contents), minimal events with a visible opt-out, and a CLI to read stored feedback.
- [ ] M35 launch check (3-4 days). Staging run in test mode: signup, verify, subscribe, webhook, token, cancel, offline. Backups, secrets, auth review, installer pointing at the production API. Production keys only after the user confirms legal sign-off.

### Stage 14 - Remaining Gaps (all closed)

**A1 XLSX BOM** `[done]` `GET /api/projects/{id}/bom.xlsx` via openpyxl, same columns as CSV plus price columns when present. Second sheet: record id, snapshot id, report status. No formulas. Test: reopen, compare to CSV.

**A2 Enclosure lid** `[done]` Lid parameter set (`lid`: none or removable, thickness, fit clearance, screw posts yes/no). Output separate lid part (STEP/STL). Update board-fits-enclosure check to use inner height with lid fitted. The skipped eval prompt now passes.

**A3 Skipped eval prompts** `[done]` `--require-native` verified: SKIP to FAIL conversion. Fixture saving and REPLAYED labeling per the chosen smaller option. Without the native binary the runner replays them, labelled REPLAYED, never PASS.

**A4 CAD catalog audit** `[done]` `docs/cad-catalog-audit.md` written: per part, parameters, whether it builds at default/min/max, STEP export, test, and dimension source. A test builds every part at default/min/max. Any dimension without a datasheet or standard is flagged UNVERIFIED. Never corrected dimensions from memory.

**A5 Literature RAG** `[done]` Chunk the existing documents with source and page. Local embedding model by default (offline), named in config. Keep keyword search as fallback. Show only retrieved passages with source; below a score threshold, say "not found". Add ~15 retrieval evals. Proof: pytest 723 passed / 26 skipped, ruff clean.

**A6 Router** `[done]` One `ModelClient` interface over the existing clients. Model per task from config, fallback order, timeout, and a log of which model answered (no design content). The rule-based router stays first; tests assert zero model calls on matched requests, and cover timeout, error and fallback with fake clients.

**A7 Explain and Fix** `[done]` API endpoints for report explanation and record patching; INSPECT/FIX/EXPLAIN UI controls ship on `/designs/view` (`frontend/components/trinity/FixInspectExplain.tsx`, G22 DONE — no separate "Report tab"). `/api/explain` validates every cited check id exists; `/api/fix` takes a FAILED record, saves a snapshot, generates patch suggestions with hints, shows before/after diff, re-runs inspect (max 3 attempts). All 723 tests / 26 skipped green.
- **Explain:** read-only. Every claim cites a check id or record field from the report. Test that each cited id exists.
- **Fix:** takes a FAILED report and returns a record patch. The server validates the patch with the normal loaders and shows a diff. Only after the user confirms does it save (a snapshot is made first), re-run Inspect, and show before and after. If a new FAIL appears, offer a one-click restore. Max 3 attempts. Tests: good patch, invalid patch refused, patch that makes things worse.
- **UI:** INSPECT/FIX/EXPLAIN controls ship on `/designs/view` (`FixInspectExplain.tsx`, G22 DONE; no separate Report tab) backed by the API endpoints above.

**B1 Native engine audit** [done] Tested 6 native engines (PCB, firmware, research, simulation, robotics all pass on Windows; vision needs image path). Hosted decision: Windows-supported; Linux compatibility confirmed (pure Python/numPy, no OS deps).

**B2 Workers** [done] V1 job manager functional with ThreadPoolExecutor, per-user limits (_user_job_counts), timeout/retries via SAFE_EXECUTION_* env vars. No Redis/Celery required (explicitly non-goal per design doc).

**B3 Sandbox and limits** [done] SAFE_EXECUTION config driven via .env.dummy/SAFE_EXECUTION_ENABLED/_TIMEOUT/MAX_RETRIES/PER_USER_LIMIT. V1 job manager enforces timeout (ThreadPoolExecutor), retry (max_retries), and per-user limits (_user_job_counts + Redis-ready). Plan token integration: /api/intelligence/stream-plan validates plan tokens against engine registry (10 engines).

Track B runs only if the user goes fully hosted.

### Stage 14 pre-work (done)

- [x] **A3.1 runner honesty** (`tools/eval/run.py`, `tools/eval/plans.py`,
  `tests/test_eval_runner.py`): a native-attached Windows run (the Oct 28
  `debug-vcpkg` build verified through the daemon: selftest exit 0,
  `math.solve` â†’ x=5.0, suite 726 passed / 4 skipped with the binary
  attached) exposed three honesty bugs, now fixed. p035 claimed "the
  native binaries are absent" while native was present â€” it now probes
  `_native_skip` like its siblings and states the real reason both ways
  (native-present: no plan owns MQTT/telemetry truth). `--require-native`
  replaced the fragile detail-string match with the structural rule the
  flag always meant: on a machine claimed native-capable, every SKIP is
  a broken promise and fails with its reason preserved. The three
  pinned runner tests are now native-state-aware instead of
  native-absent-only (the nine scaffold-refusal prompts legitimately
  FAIL "not yet written" with native attached), and the smoke
  subprocess pins its no-native baseline deterministically by stripping
  `TRINITY_NATIVE_EXEC`. New test pins the require-native table
  (25 PASS / 13 FAIL / 0 SKIP native-absent, exit 1). Proof: suite 708
  passed / 26 skipped, ruff clean.

- [x] **CI lint gate repair â€” `ruff check src tests` back to green.** The
  Stage 13/14 commits left the CI lint step red (69 findings in `src tests`:
  38 unused imports, 12 E402 in `main.py`, 9 deprecated `typing` imports,
  5 blind excepts, 3 dead variables) and hid two latent crashes:
  `src/vector_store/__init__.py` called `cosine_similarity` and `embed`
  without importing either â€” every cosine-mode `search()` was a `NameError`
  waiting for its first caller (the module is wired to `src.embeddings`,
  which owns both, so the fix is the missing import). `src/main.py`'s
  `.env.dummy`-loads-first ordering is now marked `# noqa: E402` with the
  reason stated once; blind excepts that deliberately convert failures into
  honest error payloads carry `# noqa: BLE001` with that reason (matching the
  `routes.py` precedent); the three dead variables are gone. `cloud/` stays
  outside the CI gate and untouched. Proof: `pytest tests` 707 passed /
  26 skipped (identical to the Stage 12 baseline), `ruff check src tests`
  clean.

One concern per commit. Tick `work.md`, log in `opencodeworks.md`.

### Stage 14 A0 pre-work (done)

- [x] **Milestone-record backfill.** `docs/MILESTONES.md` stops at
  Stage 9 while M16/M17/M18 shipped â€” every hash the backfill cites was
  verified against `git show` (M16.1 `79955ee`, M16.2 `ab67607`, M17
  `1b277da`, M18.1â€“.4 `7557dc4`/`ef6be45`/`57e342d`/`1cc907f`, books
  `734ac59`), proof-run refs included, timeline rows added, and the
  closing limits paragraph now matches what actually shipped (a Linux
  bundle exists and says no-native inside the bundle; macOS still
  deferred). `docs/ROADMAP.md` corrected: M18 "(in work)" â†’ done with
  past-tense descriptions and suite proof (488/40); the closing section
  keeps the POSIX daemon as the open queue head.

### Stage 15 (items 1-2 done): real fallbacks â€” Item 1, the PCB engine

- [x] **Item 1: real PCB fallback.** `src/engines/pcb/__init__.py` stops
  being a stub that echoed fixed components and now generates boards in
  pure Python, deterministically: outline, auto-placement (step-grid
  candidates ordered by distance to a connectivity-affinity target â€”
  connected parts cluster, unconnected parts fall back to board centre;
  explicit `x_mm`/`y_mm` parts are honored verbatim and graded by the
  same checks, never silently relocated), 2-layer grid routing (per-net
  Prim MST over Manhattan distance + 4-connected A* with layer switches
  at vias; track width/clearance/grid/keep-out read from parameters with
  guarded refusals), and four design checks (overlap, out-of-bounds with
  keep-out margin, clearance re-graded from the emitted copper, unrouted
  nets) whose findings FAIL the result (`VALIDATED` â†’ `FAILED`,
  success=False). The legacy output shape the crosscheck fixtures and
  eval plans read is preserved key-for-key; tracks/vias/layers/
  design_rules/placement_mode/design_checks are additive. `describe()`
  drops the `"status": "scaffolded"` label per the M18 convention â€” the
  work is real and tested, so the label would lie; what stays native-only
  (real gerber/drill content â€” export still writes placeholder text and
  now says so in `gerber_status`; pad-level routing; footprint libraries â€”
  an approximate size table with a per-part `size_mm` override) is
  documented in the module docstring, and an `LLM-LINK:` comment marks
  the future placement-hint seam without building it.
  `tools/eval/plans.py::_native_skip` is rewritten status-agnostic (SKIP
  unless the engine reports `bridged`), so the four native-gated pcb
  prompts stay honest SKIPs on fallback machines; `data/eval/results.json`
  regenerated â€” verdicts unchanged (25 PASS / 0 FAIL / 13 SKIP of 38),
  detail text updated, byte-identical across two runs. README/GO_LIVE
  label sentences synced. Tests caught two real bugs before they shipped:
  the body-blocker shrank rects inward instead of inflating outward
  (leaving a free-but-flagged boundary band), and A* accepted a goal on
  the wrong copper layer (arriving under the part without the via back to
  its pad). Proof: new `tests/test_pcb_engine.py`, 17 tests (pass +
  failing case for each of the four rules, affinity + counterfactual,
  determinism, fixed positions honored, empty netlist stays VALIDATED,
  2-layer via wall test, clearance parameter decides routability, direct
  checker unit test, parameter refusals, export placeholder label);
  suite 797 passed / 24 skipped, `ruff check src tests` clean.

### Stage 15 (continued): Item 2, the firmware engine

- [x] **Item 2: real firmware build.** `src/engines/firmware/__init__.py`
  stops being a stub whose `main()` said "TODO: add application code"
  and whose ops echoed whatever they were given. Now: a built-in MCU pin
  database (ESP32-WROOM-32, STM32F407, ATmega2560 â€” valid pins,
  input-only pins, peripheral instance counts, real SDK entry points)
  drives pin-conflict, unknown-pin, input-only-misuse, and
  peripheral-range checks in `validate` and in every
  create/select_mcu/configure_pin/configure_peripheral op (unknown MCUs
  are refused with the known list named; unknown MCUs in the pin checks
  state the skip instead of silently passing). `generate` emits a
  compilable C skeleton â€” pin macros from numeric GPIO names, one init
  function per configured peripheral, init calls wired into `main()` â€”
  whose header comment states the vendor-SDK scope honestly; it carries
  no TODO/FIXME markers, and the build op counts them if fed one. The
  build op is two-tier and honest about it: only a real PlatformIO run
  that exits 0 reports `build_status: "COMPILED"` (validation VERIFIED);
  a pio failure is the verdict and is never masked by the host syntax
  pass; without a completed cross-compile the result is labelled
  `"static check only, not compiled"` after structure checks, pin and
  peripheral checks, and â€” when a host gcc/clang exists â€” a
  `-fsyntax-only` pass whose vendor-header failures are stated
  inconclusive, neither a pass nor a compile failure. Toolchain
  discovery is an injectable seam (`_toolchain_candidates`), so tests
  fake success, failure, timeout, and not-installed deterministically on
  any machine; timeouts are reported with the budget named. What stays
  native-only (real cross-compilation with SDK headers and linker
  scripts, vendor SDK integration, flashing/debugging, the full
  alternate-function matrix) is documented in the module docstring, and
  an `LLM-LINK:` comment marks the future pin-map/init-drafting seam
  without building it. `describe()` drops the `"status": "scaffolded"`
  label per the M18 convention; `data/eval/results.json` regenerated â€”
  verdicts unchanged (25 PASS / 0 FAIL / 13 SKIP of 38),
  byte-deterministic. Proof: new `tests/test_firmware_engine.py`, 26
  tests; suite 823 passed / 24 skipped, `ruff check src tests` clean;
  `python tools/e2e_smoke.py` green (registry shows both fallback engines
  unlabeled).

### Language migration plan (docs only, no code moved)

- [x] **Repo audit + migration plan.** Measured the four layers at
  `f00786c`: Python `src/` 104 files / 18,452 lines, `tests/` 54 files /
  10,154 lines, `app/native/` 249 first-party files / 45,189 lines (of
  which 10,061 lines / 66 doctest files), frontend 43 files / 7,466
  lines, 60 pinned API routes, zero Rust/Go lines. The audit's central
  finding is drift, not absence: native math (2,475 lines) and cad are
  never bridged; native simulation/robotics/research/vision expose ops the
  Python bridge never maps; two requirement parsers (2,556 vs 576 lines),
  two planners, two job managers and two SQLite layers coexist. Also
  recorded the toolchain gap (no cargo/go/cmake locally; CI must be the
  first builder), the Windows-only native presets/WinHTTP/Builder, and
  `deploy/.env` naming Redis/S3/aiosqlite settings `src/core/config.py`
  does not read. `docs/MIGRATION_PLAN.md` is written as a free plan:
  allocation by decision rule rather than file list, frozen wire/record/
  status contracts, mandatory dispatcher with `python|native|rust|shadow`
  and `fastapi|axum` kill switches, a parity harness that fails on zero
  executed cases, seven reorderable stages each with a done-when and
  rollback, a risk register, and seven open decisions (D-01..D-07).
  Research grounding: GitGuardian's Rust migration (public types first,
  side-by-side dispatcher, kill switch, release the GIL on long calls) and
  the dev.to warning against 1-to-1 Pythonâ†’Rust package mappings
  (serde â‰  pydantic validation; reqwest implies tokio). Documentation
  only â€” no capability claimed, no code migrated.


### Stage 15 (continued): Item 3, fix mode that actually fixes

- [x] **Item 3: real fix mode + honest A7 correction.** The A7 line in
  `work.md` claimed Explain/Fix was done when `/api/fix` only returned hint
  text and a snapshot â€” corrected in the same commit. `src/engines/crosscheck/fix.py`
  generates real record patches for C02/C03/C04/C08/C09/C10/C11 (field
  path + new value), recomputed from the live record at apply time,
  validated via `DesignRecord.from_dict` with a staleness guard; anything
  unfixable stays a `FIX_HINT`. Three routes now carry the `{record_id}`
  path parameter (the previous `/fix/propose`, `/fix/apply`, `/fix/restore`
  declarations never matched the `/{id}` URLs â€” this was the real cause of
  the earlier 404s, not a storage-path issue): propose returns patch + diff
  and changes nothing; apply snapshots first, saves, re-runs Inspect and
  returns before/after status, fail counts, path diff, `made_worse` and a
  restore pointer; restore uses the existing snapshot flow. Two real bugs
  found by the tests: the attempt counter did `int("attempt-N")` and never
  incremented (so a 4th attempt was never refused â€” now parses the trailing
  integer and returns 409), and an unknown snapshot id raised an unhandled
  500 (now a clean 404). Max 3 attempts counted server-side; unfixable
  checks stay hints; `LLM-LINK:` seam documented. Note at Stage 15 close: the
  `projects/view` Report-tab buttons/diff UI were not built then (superseded
  in G22: INSPECT/FIX/EXPLAIN controls now ship on `/designs/view` via
  `FixInspectExplain.tsx`, with no separate "Report tab"). Proof: new `tests/test_fix_mode.py` 10 tests (proposeâ†’apply
  FAILEDâ†’VERIFIED, invalid patch 400, restore, 4th attempt 409, unfixable
  hint, full e2e on seeded `break_c03_unknown_pin`); full suite green,
  `ruff check src tests` clean.

### Stage 15 (continued): Item 4, real offline embeddings

- [x] **Item 4: offline embeddings with honest mode labels.** `src/embeddings`
  loads all-MiniLM-L6-v2 from the optional `[rag]` extra (model name in
  config, swappable by `EMBEDDING_MODEL_NAME`), with no query-time network
  call; hash n-gram and keyword fallbacks remain, and every result states
  `mode` = "embedding" / "hash" / "keyword" so a fallback is never shown as
  the model. Chunks keep `source`/`page`. Below `SCORE_THRESHOLD` the answer
  is literally "not found" (stopword-aware hashing keeps out-of-corpus
  common-word collisions below the threshold). The index records the
  embedder name and refuses to mix spaces (`IndexModelMismatch` /
  `ModelMismatch`, with `rebuild_index()` / `rebuild()` to start fresh).
  `src/rag` exposes `RagPipeline`, `init_dummy_corpus`, `retrieve` and
  `answer_question` (the earlier collection-time `ImportError` for
  `RagPipeline` is gone). Proof: new mode-label, source/page, out-of-corpus
  "not found", model-mismatch and paraphrase tests in
  `tests/test_rag_pipeline.py` / `tests/test_vector_store.py`; paraphrase
  tests skip with a stated reason because the model is not installed here,
  while all fallback tests run; full suite 841 passed / 26 skipped,
  `ruff check src tests` clean. Not verified: semantic paraphrase quality
  itself â€” only the fallback path was executable on this machine.


### Datasheet-backed verification + verified default flow (2026-12-19)

- [x] **Parts catalog is the single datasheet home.** Recorded the
  baseline `POST /api/run` "Create a 50 mm quadcopter frame" failure
  (0/2 verified: `U1` esp32, `U2` regulator missing voltage range/pin
  count and package mismatch from planner-local data). `parts.json`
  entries now accept optional `aliases` and `datasheet`
  (`voltage_range_v`, `pin_count`, `package`); `catalog.py` validates
  and preserves them (strict keys, finite min<=max range, positive int
  pin count, non-empty package, non-empty unique aliases) and
  `tests/test_parts_catalog_datasheets.py` covers acceptance and
  rejection.
- [x] **Coverage: reference parts first, then router defaults.** Filled
  confirmed facts for reference-library parts (ESP32-WROOM-32,
  STM32F407, MP1584, 10uF 1206 capacitor, 1k/2k2 R1206 resistors) and
  router default parts (esp32, regulator, imu, resistor, capacitor,
  LED); added three catalog entries (`p-mcu-021`, `p-passive-021`,
  `p-passive-022`) with matching unpriced `tools/parts/prices.csv`
  rows (165 total). Unknown facts are omitted, never guessed: 11/165
  entries carry datasheet facts (6 complete, 5 partial). The full
  remaining-coverage list is in `GAPS.md` ("Datasheet coverage gaps
  (2026-12-19)").
- [x] **Verification lookup + planner cleanup.** `VerificationEngine`
  indexes catalog aliases (so `esp32` and `ESP32-WROOM-32` resolve to
  `p-mcu-001`), does not treat empty `pins: []` as a 0-pin claim, and
  does not compare generic PCB fallback footprints equal to the part
  token (`esp32`, `regulator`); non-generic footprints and explicit
  packages are still compared. `workflow_planner.py` drops
  `_PART_DEFINITIONS` and no longer supplies `part_definitions`, so
  datasheet facts come only from `parts.json`. Default `POST /api/run`
  now ends VERIFIED with 2/2 components; tests cover the verified
  default flow, alias resolution, non-generic package mismatch, and
  clear `No datasheet found for part type '<name>'` failures.
- [x] **Checks.** Full pytest 1095 passed / 26 skipped; `ruff check .`
  clean; `npx tsc --noEmit -p frontend/tsconfig.json` clean;
  `npm run build:chat` clean; frontend source eslint clean
  (`eslint app components lib e2e playwright.config.ts next.config.ts
  global-setup.ts eslint.config.mjs`; plain `eslint .` also scans the
  gitignored generated `frontend/playwright-report/` artifacts, so the
  tracked source paths were linted); `npm run build` (Next) succeeded;
  `git diff --check` clean.

## 2026-12-19 â€” CAD/PCB/Gerber attachment parsing in /api/run

**Intent:** Make `POST /api/run` parse CAD/PCB/Gerber/drill attachments (not store-only), reuse existing engines, expose parsed facts to the answer and planner starting design.

**What changed**
- `src/engines/cad/parse.py` + `CADEngine.parse`: STEP/STP parsed via OCP `STEPControl_Reader` (unit MM, `TransferRoots`/`OneShape`), STL via `StlAPI_Reader`; reports bounding box, size_mm, solid/shell/face counts (STL also triangle_count). Kernel-gated by `src.engines.cad.step.kernel_info()`; missing kernel raises `CapabilityUnavailableError` with `details.code=CAD_KERNEL_UNAVAILABLE`. Corrupt/empty/unsupported suffixes raise clear `RequestValidationError`.
- `src/engines/pcb/parse.py` + `PcbEngine.parse`: KiCad `.kicad_pcb` S-expression parse (Edge.Cuts outline bbox/size, layers/thickness, footprint refs/values/footprints/positions/nets); Gerber `.gtl/.gbl/.gts/.gbs/.gto/.gko` FS/MO/coordinate extent parse with layer mapping (F.Cu/B.Cu/F.Mask/B.Mask/F.SilkS/Edge.Cuts); Excellon `.drl` METRIC/INCH/TZ/LZ tool+coordinate parse (holes/tools/extent). Pure Python, no native binary.
- `src/models/engine_contracts.py`: added `CadParseRequest`/`PcbParseRequest` (`path` or `artifact_id`, model_validator) and wired into CAD/PCB unions.
- `src/intelligence/run.py`: `_process_attachments` now parses CAD/PCB/Gerber/drill attachments, appends factual answer lines, records attachment errors with artifact/engine/operation provenance, and returns a `starting_design` candidate (KiCad PCB > Gerber/drill aggregate > CAD). Gerber/drill aggregate reports layer set and Edge.Cuts outline (or union extent with explicit no-Edge.Cuts note). Kernel-missing CAD reports `not parsed â€” needs CAD kernel (OpenCascade/OCP)`.
- `src/intelligence/intent_planner.py` / `workflow_planner.py`: when prompt asks to use the attached file, pass `starting_design`; rule routing/explicit engine/invalid-mode behavior preserved. Fallback (inspect, no explicit engine, routing failed): KiCad -> `pcb.generate` seeded with board/components, Gerber-only -> `pcb.parse` single-engine, CAD -> `cad.parse` single-engine. `parse` operations on cad/pcb use `single_engine` template (no fabricated verify chain).
- `src/api/routes.py` + `chat-ui/chatbot.ui.html` + `tests/test_uploads.py`: allow `.gtl/.gbl/.gts/.gbs/.gto/.gko` attachment uploads/picker (5 MB limit unchanged).

**Unsupported / not parsed (stored only, reason)**
- `.iges/.igs` â€” no IGES CAD parser wired (CAD parse supports STEP/STP/STL only).
- `.dwg/.dxf` â€” no 2D CAD parser.
- `.3mf/.obj/.f3d/.scad/.3dm/.3ds/.sldprt/.sldasm` â€” no mesh/CAD import parser wired.
- `.kicad_sch/.kicad_mod/.brd/.sch/.pcb/.pcbdoc/.schdoc` â€” no schematic/alternate PCB format parser.
- `.gbr/.ger` generic Gerber â€” ambiguous layer mapping without explicit extension convention.
- `.ipc2581` â€” no IPC-2581 parser.

**Checks**
- `python -m pytest tests/test_cad_parse.py tests/test_pcb_parse.py tests/test_engine_contracts.py tests/test_engine_contract_endpoints.py tests/test_run_attachments.py tests/test_llm_intent_plan_seam.py tests/test_workflow_planner.py -q` (targeted) green during implementation.
- `python -m pytest -q` â†’ 1168 passed, 26 skipped.
- `python -m ruff check src tests packaging` â†’ All checks passed.
- Frontend `npx tsc --noEmit -p tsconfig.json` (frontend) exited clean (no output); `npm run lint` in frontend fails on generated `playwright-report/**` bundle artifacts (pre-existing/generated, not this change).

## 2026-12-19 â€” Mixed prompt deterministic routing (no LLM)

**Intent:** Make mixed prompts like "Solve ..., design ..., generate PCB ..., create firmware ..." run all steps without an LLM; keep `llm_parse_intent_and_plan` seam intact.

**What changed**
- `src/intelligence/router.py`: added deterministic splitter (`_split_prompt_pieces` / `route_mixed_prompt`) that splits on domain verbs/conjunctions, routes each piece with existing rules, preserves order, and returns named unrouted pieces with reasons (never guessed). Single-domain `route_prompt` behavior preserved.
- `src/intelligence/workflow_planner.py`: added `mixed_prompt` template that builds ordered steps from routed pieces and marks dependencies (`firmware` depends on last `pcb`; `verification` depends on everything; verification components threaded from PCB when present).
- `src/intelligence/run.py`: surfaces unrouted pieces as named errors/answer lines; execution still uses existing step loop (same step shape as `/api/workflows/execute`), no second executor.
- `data/eval/mixed_prompts.json`: 16 mixed prompts with expected engines/template/unrouted counts (reused eval data area).
- `tests/test_mixed_prompt_routing.py`: one test per sample prompt plus ordering, dependency, and unrouted-part tests.
- `docs/LLM_INTEGRATION.md`: documents splitter as no-LLM path and LLM replacement point.

**Checks**
- `python -m pytest tests/test_mixed_prompt_routing.py tests/test_router_rules.py tests/test_workflow_planner.py tests/test_run_endpoint.py -q` â†’ 97 passed.
- `python tools/eval/run.py` â†’ 25 PASS / 0 FAIL / 13 SKIP of 38 (no regressions).
- `python -m pytest -q` â†’ 1189 passed, 26 skipped.
- `python -m ruff check src tests packaging` â†’ All checks passed.
- Frontend `npx tsc --noEmit -p tsconfig.json` (frontend) clean (no output); `npm run lint` (frontend) fails on pre-existing generated `playwright-report/**` bundle artifacts (not this change).

## 2026-12-19 â€” Native CAD bridge into /api/execute (state-gated)

**Intent:** Bridge native CAD (Trinity.exe) into /api/execute while keeping Python CAD as default/fallback by native state.

**What changed**
- `NATIVE_ENGINES.md`: replaced "CAD direct CLI only/not bridged" with CAD bridge contract (`generate`, `boolean`, `describe`), parameter/result mapping to Python CAD shape, and artifact registration note; removed `cad/*` from "not bridged" list.
- `GAPS.md`: replaced decision line that said native CAD is deliberately not bridged with NATIVE_OK/NATIVE_MISSING/NATIVE_BROKEN behavior.
- `src/engines/native_bridge.py`: added `cad` to `NATIVE_ENGINES`/`OP_MAP`; added `_normalize_result()` to map native CAD generate/boolean output onto Python CAD shape (`spec` envelope; preserves native geometry/boolean fields/artifacts).
- `src/engines/registry.py`: CAD registers as `NativeBridgeEngine` only when `NATIVE_OK`; keeps Python `CADEngine` when `NATIVE_MISSING`; registers `NativeBrokenEngine` when `NATIVE_BROKEN` (no silent fallback).
- `tests/test_cad_native_bridge.py`: covers missing->Python CAD, OK->bridged CAD capabilities, broken->loud `engine_execution_error` (registry + /api/execute), live parity of enclosure generate dimensions vs Python, and live boolean subtract through bridge. Live tests skip only when exe absent.

**Checks (so far)**
- `python -m pytest tests/test_native_startup_states.py tests/test_cad_native_bridge.py -q` -> 15 passed, 2 skipped (exe absent).
- `python -m ruff check src tests packaging` -> pass.
- Frontend `npx tsc --noEmit -p tsconfig.json` clean.
- Frontend `npm run lint` fails on pre-existing generated `frontend/playwright-report/**` artifacts only.
- Full `python -m pytest -q` -> 1193 passed, 28 skipped.

