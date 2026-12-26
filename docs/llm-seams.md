# LLM seams (M23)

The link-up doc for the other developer: where a model may plug in,
what it may do there, and what is structurally out of reach. The rule
this whole system already settled and M23 codifies (`decided.md`,
Phase 4):

- a model may **propose** record edits, write or rephrase report
  prose/note fields, and plan multi-step flows through engines;
- a model may **never** set a check verdict, alter `location` /
  `reason` evidence, or mark a record VERIFIED. Verification is
  deterministic-only: the checks module reads no model output.

## The seams, one by one

### 1. Proposed record edits — `PUT /api/projects/{id}`

A model proposes an edit as a full candidate record body (the stored
shape). The route validates it with the very same
`DesignRecord.from_dict` load uses, so a record this build cannot
later read back cannot be saved — proposed or human. The edit then
meets the report like any other: the checks run fresh against the
stored record at report time. Proposing is the model's whole reach
here; nothing about the edit can set a verdict, because verdicts are
computed, never carried — `assemble_report` runs `run_checks` fresh
on every request (the report is generated, never stored).

### 2. Report prose and notes — `src/engines/crosscheck/report.py`

The report carries prose (the page's footer notes, the JSON rows'
`hint`) that a model may rephrase or write — constrained to words that
restate what the checker already said. What the prose may not do:
invent a new tolerance, new semantics, or reword a `reason` in a way
that changes its truth, because those columns are the evidence. The
shipped `hint` column is repo-owned text keyed per check id for
exactly this reason (the Phase 0 decision in the module docstring):
a hint a model generated can say things the system does not mean.

### 3. Multi-step flows — `/intelligence/stream-plan` + `/workflows/execute`

A model proposes a plan: a list of engine calls with parameter
threading (`{node:<id>}.result.<path>`) whose shape
`src/intelligence/plan.py` validates (roster-only engines, acyclic,
bounded). The workflow executor owns execution: each node's engine
runs, and its `EngineResult` lands as a new `engine_checks` entry on
the design record. The verdict comes afterwards, from the crosscheck
module reading the recorded engine result — the model that proposed
the flow never decides whether the result passed.

### 4. Fix mode - `/api/fix/propose/{id}` + `/api/fix/apply/{id}` + `/api/fix/restore/{id}`

A model (future) may propose a fix as text, but the shipped fix path is deterministic: `src/engines/crosscheck/fix.py` generates rule-based patches for C02/C03/C04/C08/C09/C10/C11 recomputed from the live record. A patch is validated through `DesignRecord.from_dict` and a staleness guard before apply; invalid/stale patches are refused. Apply snapshots first (`fix:attempt-N`), saves, re-runs the report, and returns before/after + `made_worse` + a restore pointer (max 3 attempts). Unfixable checks remain hints (`FIX_HINT`). The model never chooses the verdict and never bypasses validation. The INSPECT/FIX/EXPLAIN controls ship on `/designs/view` (`frontend/components/trinity/FixInspectExplain.tsx`, no separate "Report tab") backed by this API flow.

### 5. RAG / embeddings - `src/rag` + `src/embeddings`

Retrieval is offline and labelled. A local embedding model (`EMBEDDING_MODEL_NAME`, default `all-MiniLM-L6-v2`) is used only when present; otherwise the system falls back to deterministic hash n-gram or keyword search, and every result carries its `mode` (`embedding` / `hash` / `keyword`) - a fallback is never presented as the model. Answers below `SCORE_THRESHOLD` return "not found" (no nearest-junk). The index records the model name and refuses to mix vector spaces (`IndexModelMismatch`; rebuild to start fresh). A future model may rephrase/rerank, but may not fabricate sources or hide the mode.

## The never-side

One rule, enforced at each seam:

| The model's temptation | Who enforces the refusal |
|---|---|
| Set a check verdict | `check.py` - verdicts are computed from the record; no input field carries one. |
| Alter `location` / `reason` evidence | Writes go only through validated record load/save; report recomputes verdicts at read time. |
| Mark a record VERIFIED | `overall_status` is the conjunctional fold (every check PASS, C00 gate included); nothing stores or accepts it as an input. |
| Apply an unvalidated / stale fix | `fix.apply_patch` + `DesignRecord.from_dict` + staleness guard; snapshots + restore on the apply path. |
| Present fallback retrieval as the model / mix vector spaces | `embed_with_mode` labels mode; index refuses model-name mismatch. |

Adding a new seam means stating, in code where the proposer sits, what it may propose and which layer enforces the never-side - add a row here when it happens.
