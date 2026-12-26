# LLM integration point: intent + workflow planning

Trinity's shipped prompt path is deterministic and makes **no LLM or external
API calls**. Step 7 isolates the one planning seam a separate developer can
replace later:

- **File:** `src/intelligence/intent_planner.py`
- **Function:** `llm_parse_intent_and_plan(prompt, *, mode=None, engine=None)`
- **Marker:** `LLM INTEGRATION POINT`

`POST /api/run` calls `run_prompt()`, which calls this function before any
engine executes. The shipped body delegates only to the rule-based
`route_prompt()` and fixed-template `plan_workflow()`.

## Shipped no-LLM path

The no-LLM path is deterministic rule routing + a deterministic splitter:
`route_prompt()`/`route_mixed_prompt()` split a prompt on domain verbs and
conjunctions, route each piece with the existing deterministic rules in
`src/intelligence/router.py`, keep the user's order, and return named unrouted
parts with a reason when a piece cannot be routed (never guessed to an engine).
`plan_workflow()` in `src/intelligence/workflow_planner.py` turns the routed
pieces into a fixed plan (including mixed plans) with dependency edges
(firmware depends on PCB; verification depends on everything). `run_prompt()`
executes that plan through the existing tracked engine/job execution path (the
same step shape used by `POST /api/workflows/execute`).

An LLM replaces this splitter/planner at the `llm_parse_intent_and_plan` seam:
keep the `{intent, plan}` contract, but let the model propose the pieces/plan
and then validate them against typed engine contracts before execution. Do not
add a second executor.

```text
POST /api/run
  -> run_prompt(prompt, mode=..., engine=...)
     -> llm_parse_intent_and_plan(prompt, mode=..., engine=...)   # LLM INTEGRATION POINT
        -> route_prompt(...)       # deterministic rules/splitter -> {engine, params[, pieces, unrouted]}
        -> plan_workflow(intent)   # fixed/mixed template -> {template, steps[, unrouted]}
     -> execute each step through the typed engine path
     -> deterministic answer, files, calculations, docs, errors
```

The seam returns the same two structured pieces the runner already uses:

```json
{
  "intent": {
    "engine": "math",
    "params": {
      "operation": "solve",
      "parameters": { "expression": "x**2 - 4 = 0" }
    }
  },
  "plan": {
    "template": "single_engine",
    "steps": [
      {
        "id": "math_solve",
        "engine": "math",
        "operation": "solve",
        "parameters": { "expression": "x**2 - 4 = 0" },
        "depends_on": [],
        "status": "pending"
      }
    ]
  }
}
```

- `intent` is the plain `{engine, params}` route. `params` is
  `{operation, parameters}` with structured values for that engine's typed
  request contract.
- `plan.steps[]` each carry `id`, `engine`, `operation`, `parameters`,
  `depends_on` and `status`. Design routes (CAD/PCB) use the fixed
  `cad_pcb_firmware_verify` template (CAD -> PCB -> firmware -> verification,
  starting at PCB when PCB was routed); other routes use `single_engine`.
- `mode` accepts `inspect` (the default), `fix`, and `explain`; `fix` and `explain` target the cross-check report/fix workflow on a stored design record (addressed by `record_id`) instead of inspecting a new prompt, while `engine` is an optional explicit
  engine override. Unsupported modes/engines and unmatched prompts raise the
  normal structured `RequestValidationError` (HTTP 422 at the route).

## Plugging in a model later

Replace the body of `llm_parse_intent_and_plan` (and only that function or its
new helpers) at the `LLM INTEGRATION POINT`. Keep the return contract above so
`run_prompt` and `POST /api/run` stay unchanged.

1. Use the existing provider abstraction in `src/llm/adapters.py`
   (`get_adapter()`, `available()`, `generate`/`stream`); provider environment
   variables and concrete providers are documented in the repository-root
   `LLM_INTEGRATION.md`. Do not call model APIs from the frontend or engines.
2. Ask the model for one JSON object only, then parse it strictly. The model
   may propose `intent` and `plan`, never execute tools itself.
3. Validate the proposal:
   - `intent.engine` must be a supported engine and `intent.params.operation`
     must be one of that engine's capabilities.
   - `intent.params.parameters` and every step's `parameters` must satisfy the
     typed request models in `src/models/engine_contracts.py`.
   - Step ids must be unique, dependencies must reference real steps, and the
     plan must be a bounded acyclic graph. Reuse or extend the validation
     patterns in `src/intelligence/plan.py` and the registry checks in
     `src/engines/registry.py`.
   - No raw model prose may be passed through as executable parameters or as
     an engine call.
4. When the model is unavailable, times out, or proposes an invalid
   intent/plan, degrade honestly: call the deterministic `route_prompt()` +
   `plan_workflow()` path as the fallback, or raise a structured validation
   error. Never invent an engine result.

## Rules the model cannot override

- Engines execute real deterministic code and return typed results; the model
  only proposes which real calls to make.
- Verification verdicts come from engine validation and crosscheck, never from
  model text.
- `RunResponse` keeps the same output shape (`answer`, `steps`, `files`,
  `calculations`, `docs`, `errors`), and each step still reports its own
  `status`, `validation` and `errors`.
- The existing never-side rules for report prose, fix proposals and retrieval
  remain in `docs/llm-seams.md`.

The shipped seam is covered by `tests/test_llm_intent_plan_seam.py`; the
deterministic router and planner are covered by `tests/test_route_prompt.py`
and `tests/test_workflow_planner.py`.
