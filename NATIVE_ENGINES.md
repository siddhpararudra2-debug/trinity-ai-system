# Native engines — backend inventory

Every place the Python backend can reach the native `Trinity.exe`, what it
sends, and what the binary is allowed to answer. Native source lives in
`app/native/`; the bridge lives in `src/engines/native_bridge.py`.

The rule this file documents: the bridge advertises only operations that
exist in the binary and have a parameter contract here. An operation that is
not listed is not reachable, and an operation that is listed either returns a
real result or a clear failure — never a placeholder.

## Binary resolution and deployment

| Step | Where | Behaviour |
| --- | --- | --- |
| Explicit override | `TRINITY_NATIVE_EXEC` | Used verbatim when the path is an existing file. |
| Desktop discovery | `desktop.py::find_native()` | Searches `app/native/build/**/Trinity.exe`, preferring a path containing `vcpkg`, then the shallowest path; exports `TRINITY_NATIVE_EXEC`. |
| Conventional deploy path | `scripts/build-native.ps1` | Copies the Release binaries to `app/native/build/release-vcpkg/Release/`, which is the first path `find_native()` prefers. |
| Runtime DLLs | `bridge_child_env()` | Prepends `TRINITY_QT_BIN`, an existing PATH entry with `Qt6Core.dll`, or the `C:/Qt/<ver>/<kit>/bin` layout, plus the exe's own directory (OpenCV DLLs from vcpkg). |
| Storage isolation | `bridge_child_env(storage_root=...)` | Every child gets a private `TRINITY_STORAGE_ROOT` temp directory so it never opens Python's SQLite files. |

The desktop build is a WIN32-subsystem executable. Qt is **not** copied next
to it; discovery above supplies the Qt `bin` directory. OpenCV and its
dependencies are deployed app-local by vcpkg.

## Startup states

`src/engines/native_bridge.py::native_status()` probes once per executable
path per process with `Trinity.exe --exec` and `{"ping": true}` (a real boot,
not a file check). The result is one of:

| State | Meaning | Registry behaviour |
| --- | --- | --- |
| `NATIVE_OK` | The file exists and answered the ping envelope. | Six engines are registered as `NativeBridgeEngine` (`status: "bridged"`). |
| `NATIVE_MISSING` | `TRINITY_NATIVE_EXEC` is unset or points at no file. | Python fallback engines are registered exactly as before. |
| `NATIVE_BROKEN` | The file exists but the probe crashed, timed out, or returned no valid `pong`. | For every engine the bridge would normally own, a `NativeBrokenEngine` is registered. It advertises no operations and every call fails with `engine_execution_error` naming the state and probe detail. It never falls back silently. |

`GET /api/health` includes `native.state`, `native.exe`, and `native.detail`.
Bootstrap runs in the app lifespan, so the state is resolved before any
request is served.

## Transports

`NativeBridgeEngine.execute()` maps the Python operation to the native
operation, resolves artifact ids to file paths, and sends one request:

```json
{"request_id": "...", "engine": "pcb", "operation": "create_board", "parameters": {}}
```

1. **Daemon (default)** — one `Trinity.exe --daemon` child with a hot
   `EngineRegistry`; one JSON line in, one JSON envelope line out. A dead
   child is respawned lazily on the next call.
2. **Single shot** — `TRINITY_NATIVE_DAEMON=0|off|false|no` forces one
   `Trinity.exe --exec` process per call, with a fresh isolated storage root.

Timeouts: 30 s boot ping, 120 s per request. Stdout is UTF-8; any leading
native logging noise is skipped and the last parseable JSON line is the
envelope. Artifact files named by the envelope are copied out of the native
scratch directory into one bridge scratch directory and persisted by the
Python `JobManager`.

`describe` is not bridged. It is introspected directly by tests with a
separate `--exec` call because it is not a product capability.

## Python call sites

| Call site | What it does |
| --- | --- |
| `src/engines/registry.py::bootstrap_engines()` | Resolves native state and registers either bridge engines, Python fallbacks (`NATIVE_MISSING`), or broken-engine placeholders (`NATIVE_BROKEN`). |
| `src/main.py` lifespan | Calls `bootstrap_engines()` once per app start before serving requests. |
| `POST /api/execute` (`src/api/routes.py`) | Runs `job_manager.run_sync(engine, operation, parameters)` off the event loop; this is the only generic path into any bridged engine. |
| `JobManager.run_sync()` | Creates the job row, calls the engine, persists `pending_artifacts` via `ArtifactManager`, stores validation, and records failures. |
| `NativeBridgeEngine._resolve_inputs()` | Resolves a vision `artifact_id` through `artifact_manager` into a concrete `path`; unknown ids become `request_validation_error`. |
| `desktop.py` startup | Finds the exe, sets `TRINITY_NATIVE_EXEC`, probes the bridge once, and reports `native bridge answered a real call` / refused / failed. |
| `packaging/smoke_bundle.py` | Bundled Windows smoke test sets `TRINITY_NATIVE_EXEC=dist/native/Trinity.exe`; the Linux path deliberately sets nothing so Python fallbacks run. |
| `tools/eval/*` | Plans skip native-only expectations when `TRINITY_NATIVE_EXEC` is absent; the eval runner strips it for the no-native baseline. |
| `tests/test_native_bridge*.py`, `tests/test_native_daemon.py` | Mocked transport/state tests; live tests are gated on `TRINITY_NATIVE_EXEC`. |
| `tests/native/run_native_checks.ps1` | Runs the real exe for every entry point in the tables below and prints PASS/FAIL per engine. |

The frontend reaches these only through `GET /api/engines` (capability lists)
and `POST /api/execute`; it has no separate native transport.

## CAD

Native CAD is bridged into `/api/execute` when the native host is `NATIVE_OK`
(see the CAD contract below). Python `CADEngine` remains the registered fallback
when native is `NATIVE_MISSING`; a `NATIVE_BROKEN` host fails loudly (no silent
fallback). The direct CLI shape is validated by
`tests/native/run_native_checks.ps1` and recorded under
`tests/native-fixtures/cad/`.

## Bridged engines

### pcb

Python entry: `src/engines/pcb/` (fallback) or `NativeBridgeEngine("pcb")`.

| Python op | Native op | Required parameters | Optional | Result / artifacts |
| --- | --- | --- | --- | --- |
| `generate` | `create_board` | `width_mm`, `height_mm` | `thickness_mm`, `components: [{part, ref?, value?}]` | `design`, `board`, `component_count`; validation `VALIDATED`/`INVALID`. |
| `validate` | `validate_design` | `design` | — | `passed`, `rules[]`, `message`. |
| `add_net` | `add_net` | `design`, `name`, `pins: ["REF.PIN"]` | — | upgraded `design` with the new net and pin net names. |
| `add_track` | `add_track` | `design`, `net`, `from: {x,y}`, `to: {x,y}`, `width_mm` | `layer` (`F.Cu`/`B.Cu`) | upgraded `design` plus the new `track`. `from`/`to` only; `start`/`end` are not accepted. |
| `export` | `export` | `design` | `project` | Refuses a design that fails DRC. Emits `kicad_pcb`, `json`, the six standard Gerbers (`F_Cu` `.gtl`, `B_Cu` `.gbl`, `F_Mask` `.gts`, `B_Mask` `.gbs`, `F_Silkscreen` `.gto`, `Edge_Cuts` `.gko`) and `PTH_Drill` `.drl` when holes exist. |

Fixture: `tests/native-fixtures/pcb/` (`01_create_board` … `08_export`
walk: create, unwired validation, three nets, one track, wired validation,
export). Failure semantics: an unwired power pin is a real DRC failure, not a
warning; export then returns no files.

Gerber contract (RS-274X `%FSLAX46Y46*%` + `%MOMM*%`, absolute,
int64 micro-millimetres):

- `F_Cu` / `B_Cu`: tracks, SMD pads on their own side, all through-hole pads
  and vias on both copper layers, and `G36`/`G37` copper zones.
- `F_Mask` / `B_Mask`: pad openings expanded by 0.1 mm per side.
- `F_Silkscreen`: top-side body outlines at 0.12 mm, clipped away from every
  top mask opening so silk never sits on exposed copper.
- `Edge_Cuts`: 0.05 mm closed outline; `corner_radius_mm > 0` is approximated
  with 12 arc segments per quarter.
- `PTH_Drill`: Excellon `METRIC,TZ`, one tool per drill diameter; emitted
  only when the design has through-hole pads or vias.

The design IR round-trips `board.corner_radius_mm`,
`footprint.pads[].drill_mm`, `vias[]` (`x_mm`, `y_mm`, `diameter_mm`,
`drill_mm`, `net`) and `zones[]` (`net`, `layer`, `points[]`,
`clearance_mm`). Bottom-side SMD pads are mirrored in X before rotation;
through-hole pads and vias flash on both copper layers.

Fabrication fixtures: `tests/gerber-fixtures/src/{a_2layer,b_drills,c_pour_rounded}.json`
export through the real binary into `tests/gerber-fixtures/out/<name>/`
(committed), are parsed independently with `pcb-tools`, and are rendered to
`tests/gerber-fixtures/renders/<name>.png`. `tests/test_native_gerber.py`
reruns the loop; `tests/gerber-fixtures/REPORT.md` records the visual
findings and limitations.

### firmware

Python entry: `src/engines/firmware/` (fallback) or `NativeBridgeEngine("firmware")`.

| Python op | Native op | Required parameters | Optional | Result / artifacts |
| --- | --- | --- | --- | --- |
| `create` | `create_project` | `name` | — | `project` object (no MCU yet). |
| `select_mcu` | `select_mcu` | `project`, `mcu` | — | upgraded `project`; supported MCUs: `ESP32`, `STM32F401RE`, `RP2040`. |
| `configure_pin` | `configure_pin` | `project`, `pin`, `function`, `direction` | `pull` (`up`/`down`) | upgraded `project`. |
| `configure_peripheral` | `configure_peripheral` | `project`, `peripheral`, `kind`, then kind-specific: uart `tx`/`rx`; i2c `sda`/`scl`; spi `mosi`/`miso`/`sck`; pwm `pin` | `baud` (uart), `address` (i2c), `cs`/`freq_hz` (spi), `freq_hz`/`duty` (pwm) | upgraded `project` with pin mappings. |
| `generate` | `generate_firmware` | `project` | — | `firmware_source` artifact(s); `file_count` (3 for the selftest project: `main.cpp` plus config/support). |
| `validate` | `validate_project` | `project` | — | `passed`, rule messages. |
| `build` | `build` | `project` | — | `executed` true only when a real toolchain ran; otherwise `executed=false`, `toolchain` names what was looked for, and errors explain the refusal. |

Build needs `xtensa-esp32-elf-g++` or `arm-none-eabi-g++` on `PATH` or under
`TRINITY_TOOLCHAIN_DIR`. A machine without them gets an honest refusal, not a
fabricated binary.

Fixture: `tests/native-fixtures/firmware/` (`01_create_project` …
`06_build` walk).

### vision

Python entry: `src/engines/vision/engine.py` (fallback, inspect only) or
`NativeBridgeEngine("vision")`. Images are `png`, `jpg`, `jpeg`, `bmp`.
`path` is required unless the bridge resolves an `artifact_id` to one.

| Python op | Native op | Parameters | Result / artifacts |
| --- | --- | --- | --- |
| `image_inspect` | `load_image` | `path` | `input.metadata` (width, height, channels, format). |
| `image_resize` | `resize_image` | `path`, `width`, `height` | `output.metadata`; image artifact. |
| `image_grayscale` | `grayscale` | `path` | image artifact. |
| `image_edges` | `edge_detect` | `path`, `low` (50), `high` (150) | PNG edge image artifact. |
| `image_stats` | `image_statistics` | `path` | `statistics` (mean/std/min/max per channel). |
| `image_contours` | `extract_contours` | `path`, `canny_low`, `canny_high`, `min_area_px2` | contour statistics. |
| `image_match_features` | `match_features` | `path`, `second_path`, `distance_ratio` (0.75) | feature match statistics. |

Fixture: `tests/native-fixtures/vision/` (`probe.png` and `probe_b.png` are
committed 8×6 RGB PNGs produced by `tests/pnggen.py`). A missing file or
unknown artifact id is a clear `request_validation_error`; without OpenCV the
binary reports the capability refusal instead.

### simulation

Python entry: `src/engines/simulation/engine.py` (fallback) or
`NativeBridgeEngine("simulation")`.

| Python op | Native op | Required parameters | Optional | Result / artifacts |
| --- | --- | --- | --- | --- |
| `simulate` | `simulate_linear_motion` | `duration_s`, `initial_velocity_m_s`, `acceleration_m_s2` | `write_artifacts` (true) | `result.step_count`, trajectory summary; CSV + JSON artifacts when enabled. The engine has defaults for the motion inputs; the fixtures pass them explicitly so the expected numbers are auditable. |
| `simulate_spring_chain` | `simulate_spring_chain` | `objects[]` with `mass_kg`, `position_m` | `method` (`rk4`), simulation options | deterministic sample count and positions; CSV + JSON artifacts. |

Fixture: `tests/native-fixtures/simulation/` (`01_linear_motion`,
`02_spring_chain`).

### robotics

Python entry: `src/engines/robotics/engine.py` (fallback) or
`NativeBridgeEngine("robotics")`.

| Python op | Native op | Required parameters | Optional | Result |
| --- | --- | --- | --- | --- |
| `kinematics` | `forward_kinematics` | — (empty array means zero angles) | `joint_angles[]` | `end_effector.position` (metres), `joint_count`, `joint_angles`, per-link frames. |
| `trajectory_plan` | `plan_trajectory` | `joint_start[]`, `joint_goal[]` | `duration_s` (2.0), `dt` | `sample_count`, `start_reached`, `goal_reached`, samples. |

Fixture: `tests/native-fixtures/robotics/` (`01_forward_kinematics`,
`02_plan_trajectory`). The two-link default chain at `[0, 0]` puts the end
effector at `x=2.0 m`.

### research

Python entry: `src/engines/research/engine.py` (fallback) or
`NativeBridgeEngine("research")`.

| Python op | Native op | Required parameters | Optional | Result |
| --- | --- | --- | --- | --- |
| `search` | `search` | `query` | `limit` (5, 1–50) | `query_terms`, `total_documents`, `hit_count`, `hits[]` with ranks/scores. |

The native index is in-memory and per process. `--exec` therefore searches an
empty index and honestly returns `hit_count: 0`; indexing (`index_document`)
is a native op but is **not** bridged, and no API path promises persistent
research hits. The Python RAG routes are the production literature path.

Fixture: `tests/native-fixtures/research/` (`01_search_empty`,
`02_daemon_index_search` — the daemon indexes a note and gets one hit; the
single-shot `--exec` path always starts empty).

### CAD

The native CAD binary is bridged into `/api/execute` as engine `cad` only when
`native_status()` is `NATIVE_OK`. When `NATIVE_MISSING`, the Python CAD engine
remains registered. When `NATIVE_BROKEN`, the registry registers a
`NativeBrokenEngine` placeholder (no advertised operations) so `/api/execute`
fails loudly with `engine_execution_error` naming the broken native state; no
silent fallback.

The bridge maps native CAD output onto the Python CAD result shape so the UI
and artifact handling do not change. Native artifacts (`stl`, `json`, and any
other reported pending artifact) are copied/registered through the same
`pending_artifacts` path as other bridged engines.

| Python op | Native op | Key parameters | Result / contract |
| --- | --- | --- | --- |
| `generate` | `generate` | `type` (part name, e.g. `enclosure`/`mounting_plate`/`standoff`), `parameters` (part-specific dict; enclosure: `length`, `width`, `height`, `wall_thickness` in mm), `outputs` (optional list, e.g. `["stl","json"]`) | Returns Python-CAD-shaped `result`: `type`, `spec` (`{"type","units":"mm","parameters":<request parameters>}`), `triangle_count`, `bounding_box_mm` (`[[minx,miny,minz],[maxx,maxy,maxz]]`). Pending artifacts carry native geometry outputs (STL/JSON) with the same artifact registration path. |
| `boolean` | `boolean` | `mode` (`subtract` supported by fixture/contract), `a` (`{"type":...,"parameters"?:...}`), `b` (`{"type":...,"parameters"?:...}`), `outputs` (optional) | Returns CAD-shaped `result`: `type` (`boolean`), `spec` (`{"type":"boolean","mode","a","b"}`), `triangle_count`, and native boolean fields (`mode`, `a_type`, `b_type`, `outcome`, `volumes`) when provided. Geometry artifacts (STL/JSON) registered as pending artifacts. |
| `describe` | `describe` | (none) | Returns native describe payload (`engine`, `capabilities`, `supported_types`, etc.) as `result`; used for diagnostics/contract checks. |

Fixture: `tests/native-fixtures/cad/` (`01_describe`, `02_generate_enclosure`,
`03_boolean_subtract`).

## Native operations that are deliberately not bridged

These exist in the binary but have no Python mapping and are not advertised:
`pcb/create_board` extras `add_component`/`place_component`, firmware `describe`,
research `index_document`/`list_documents`/`clear_index`/`export_index`/`summarize_results`,
simulation project/export operations, robotics project/IK/URDF operations,
and other engine `describe` ops not listed above. Adding one to `NATIVE_ENGINES`
requires a real parameter contract, a live check, and a fixture here.
