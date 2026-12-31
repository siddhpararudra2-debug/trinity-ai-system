"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import {
  getArtifactUrl,
  getEngines,
  streamPlan,
  TRINITY_API_URL,
  type EngineInfo,
} from "@/lib/api/trinity";

/**
 * DAG execution pipeline panel (Stage 4; planned via the M15.2 PLAN
 * affordance, productized in M15.3).
 *
 * Submits a {id, engine, operation, parameters, dependencies} workflow to
 * POST /api/workflows/execute and renders every node with its truthful
 * status — completed / failed / queued (blocked by an upstream failure).
 * The PLAN affordance streams a natural-language request to
 * /api/intelligence/stream-plan; its final frame carries validated nodes
 * in this component's exact spec shape, loaded for an explicit EXECUTE —
 * never auto-run. Delta tokens render raw while the model thinks; the
 * plan's source is shown verbatim (model, or the labeled deterministic
 * router when no model endpoint is configured).
 * Product surface (when onNodesChange is wired): per-node EDIT — engine
 * and operation selects rostered from the live /engines registry, JSON
 * parameters whose parse failure is shown verbatim, dependency toggles —
 * plus a threaded-ref helper that inserts
 * `{node:<id>}.result.<path>` at the caret (paths observed from the last
 * completed run, never invented), artifact links after a completed run,
 * and a guarded node removal that names the dependents it would orphan
 * instead of breaking the graph silently.
 * No node is ever shown as "done" that did not complete server-side.
 */

export type WorkflowNodeSpec = {
  id: string;
  engine: string;
  operation: string;
  parameters?: Record<string, unknown>;
  dependencies?: string[];
};

export type WorkflowNodeOutcome = {
  id: string;
  status: string;
  job_id: string;
  result: Record<string, unknown>;
  artifacts: unknown[];
  errors: { code: string; message: string }[];
};

export type WorkflowRunOutcome = {
  success: boolean;
  nodes: WorkflowNodeOutcome[];
  errors: { code: string; message: string }[];
};

/** The node editor's in-progress payload (M15.3). */
type EditorDraft = {
  engine: string;
  operation: string;
  paramsText: string;
  deps: string[];
};

export const NODE_STATUS_LABELS: Record<string, string> = {
  completed: "COMPLETED",
  failed: "FAILED",
  queued: "BLOCKED",
};

const STATUS_STYLES: Record<string, string> = {
  completed: "dag-status-completed",
  failed: "dag-status-failed",
  queued: "dag-status-queued",
};

export function statusStyle(status: string): string {
  return STATUS_STYLES[status] ?? "dag-status-pending";
}

/** Concise engine label for a chip. */
export function nodeTitle(node: WorkflowNodeSpec): string {
  return `${node.engine} · ${node.operation}`;
}

/** Parse the editor's parameters JSON, or name the exact failure. */
export function tryParseParams(
  text: string,
):
  | { ok: true; parameters: Record<string, unknown> }
  | { ok: false; error: string } {
  try {
    const value = JSON.parse(text) as unknown;
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      return { ok: false, error: "parameters must be a JSON object" };
    }
    return { ok: true, parameters: value as Record<string, unknown> };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}

/**
 * Dotted paths inside a completed node's result dict — the honest menu
 * for threaded references: `{node:<id>}.result.<one of these>` is what
 * the workflow executor actually resolves. Depth- and size-bounded, so a
 * deep result stays a readable row of chips.
 */
export function collectResultPaths(value: unknown, prefix = ""): string[] {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return prefix ? [prefix] : [];
  }
  const out: string[] = [];
  // At each level, sibling scalars come before nested subtrees: the shallow
  // observed numbers (e.g. triangle_count) are the likeliest thread targets
  // and must not be truncated away by the chip cap behind spec's deep tree.
  const walk = (obj: Record<string, unknown>, path: string) => {
    if (path) out.push(path);
    if (path.split(".").length >= 3) return;
    const nested: string[] = [];
    for (const [key, val] of Object.entries(obj)) {
      if (val && typeof val === "object" && !Array.isArray(val)) {
        nested.push(key);
      } else {
        out.push(path ? `${path}.${key}` : key);
      }
    }
    for (const key of nested) {
      walk(obj[key] as Record<string, unknown>, path ? `${path}.${key}` : key);
    }
  };
  walk(value as Record<string, unknown>, prefix);
  return out.slice(0, 32);
}

/** Artifact entries the backend always ships; anything else is skipped. */
export function toArtifactList(artifacts: unknown[]): {
  artifact_id: string;
  type: string;
  path: string;
}[] {
  return artifacts.filter(
    (a): a is { artifact_id: string; type: string; path: string } => {
      const rec = a as Record<string, unknown> | null;
      return (
        !!rec &&
        typeof rec.artifact_id === "string" &&
        typeof rec.type === "string" &&
        typeof rec.path === "string"
      );
    },
  );
}

/**
 * Edge stroke: done→done solid green, failed edges red, queued grey.
 * Pure function so it renders without any state.
 */
export function edgeClass(from: WorkflowNodeOutcome | undefined, to: WorkflowNodeOutcome | undefined): string {
  if (!from || !to) return "dag-edge dag-edge--neutral";
  if (from.status === "failed" && to.status === "queued") return "dag-edge dag-edge--blocked";
  if (from.status === "completed" && to.status === "completed") return "dag-edge dag-edge--ok";
  if (from.status === "failed" || to.status === "failed") return "dag-edge dag-edge--fail";
  return "dag-edge dag-edge--neutral";
}

async function runWorkflow(
  nodes: WorkflowNodeSpec[],
  signal?: AbortSignal,
): Promise<WorkflowRunOutcome> {
  const response = await fetch(`${TRINITY_API_URL}/workflows/execute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nodes }),
    signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message =
      body?.errors?.[0]?.message ?? `workflow execution failed (${response.status})`;
    throw new Error(message);
  }
  return (await response.json()) as WorkflowRunOutcome;
}

export default function DagRunPanel({
  nodes,
  onNodesChange,
}: {
  nodes: WorkflowNodeSpec[];
  onNodesChange?: (nodes: WorkflowNodeSpec[]) => void;
}) {
  const [runState, setRunState] = useState<{ sig: string; nodes: WorkflowNodeOutcome[] } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [planText, setPlanText] = useState("");
  const [planning, setPlanning] = useState(false);
  const [planStream, setPlanStream] = useState<string | null>(null);
  // {label, summary} — the plan's source and the refusal reason, verbatim.
  const [planNote, setPlanNote] = useState<{ label: string; summary: string } | null>(null);
  const streamRef = useRef<HTMLPreElement>(null);

  const graphSignature = JSON.stringify(nodes);
  // Outcomes from a previous graph shape are stale — never display them.
  const outcomes =
    runState && runState.sig === graphSignature ? runState.nodes : [];

  const run = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const outcome = await runWorkflow(nodes);
      setRunState({ sig: JSON.stringify(nodes), nodes: outcome.nodes });
      if (!outcome.success && outcome.errors.length > 0) {
        setError(outcome.errors[0].message);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }, [nodes]);

  const plan = useCallback(async () => {
    if (planning || busy || !onNodesChange) return;
    const text = planText.trim();
    if (!text) return;
    setPlanning(true);
    setError(null);
    setPlanNote(null);
    setPlanStream("");
    try {
      const outcome = await streamPlan(text, (delta) => {
        setPlanStream((prev) => (prev ?? "") + delta);
      });
      if (outcome.type === "final") {
        onNodesChange(outcome.nodes);
        const label = outcome.source === "model"
          ? "PLAN FROM MODEL — EDIT THEN EXECUTE"
          : "PLAN FROM DETERMINISTIC ROUTER — NO MODEL ATTACHED";
        setPlanNote({
          label,
          summary: outcome.summary || `${outcome.nodes.length} node(s) loaded, ready to execute`,
        });
      } else {
        setPlanNote({
          label: `PLAN REFUSED (${outcome.code})`,
          summary: outcome.message,
        });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPlanning(false);
    }
  }, [planText, planning, busy, onNodesChange]);

  // Streaming deltas scroll to the newest line, plain text, no trimming.
  useEffect(() => {
    if (streamRef.current) streamRef.current.scrollTop = streamRef.current.scrollHeight;
  }, [planStream]);

  // ---------------- M15.3: node editing, artifact links, remove guard ---
  // The engine/operation roster is the live registry's truth — the same
  // rule agents are bound to. `undefined` = still loading, `null` = the
  // listing is unavailable (the editor then degrades to typed inputs and
  // says so, instead of pretending no engines exist).
  const [engines, setEngines] = useState<EngineInfo[] | null | undefined>(
    undefined,
  );
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const [removeNote, setRemoveNote] = useState<string | null>(null);
  const paramsRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!onNodesChange) return;
    let alive = true;
    void getEngines().then((list) => {
      if (alive) setEngines(list);
    });
    return () => {
      alive = false;
    };
  }, [onNodesChange]);

  const openEdit = useCallback((node: WorkflowNodeSpec) => {
    setRemoveNote(null);
    setEditing(node.id);
    setDraft({
      engine: node.engine,
      operation: node.operation,
      paramsText: JSON.stringify(node.parameters ?? {}, null, 2),
      deps: [...(node.dependencies ?? [])],
    });
  }, []);

  // Derived on every render — the save button cannot lie about validity.
  const paramsParse = draft ? tryParseParams(draft.paramsText) : null;

  const saveEdit = useCallback(() => {
    if (!draft || !editing || !onNodesChange) return;
    if (!paramsParse || !paramsParse.ok) return;
    const engine = draft.engine.trim();
    const operation = draft.operation.trim();
    if (!engine || !operation) return;
    onNodesChange(
      nodes.map((n) =>
        n.id === editing
          ? {
              ...n,
              engine,
              operation,
              parameters: paramsParse.parameters,
              dependencies: [...draft.deps],
            }
          : n,
      ),
    );
    setEditing(null);
    setDraft(null);
  }, [draft, editing, nodes, onNodesChange, paramsParse]);

  const toggleDep = useCallback((id: string) => {
    setDraft(
      (prev) =>
        prev && {
          ...prev,
          deps: prev.deps.includes(id)
            ? prev.deps.filter((dep) => dep !== id)
            : [...prev.deps, id],
        },
    );
  }, []);

  /**
   * Insert a `{node:<id>}.result[.<path>]` reference at the caret — or
   * over the current selection — where the operator is typing, never
   * appended out of sight at the end.
   */
  const insertRef = useCallback((ref: string) => {
    const ta = paramsRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? start;
    ta.setRangeText(ref, start, end, "end");
    setDraft((prev) => prev && { ...prev, paramsText: ta.value });
  }, []);

  const removeNode = useCallback(
    (id: string) => {
      if (!onNodesChange) return;
      const dependents = nodes
        .filter((n) => n.id !== id && (n.dependencies ?? []).includes(id))
        .map((n) => n.id);
      if (dependents.length > 0) {
        setRemoveNote(
          `cannot remove '${id}' — still required by: ${dependents.join(", ")}`,
        );
        return;
      }
      setRemoveNote(null);
      if (editing === id) {
        setEditing(null);
        setDraft(null);
      }
      onNodesChange(nodes.filter((n) => n.id !== id));
    },
    [editing, nodes, onNodesChange],
  );

  const outcomeById = new Map(outcomes.map((o) => [o.id, o]));

  return (
    <section className="dag-panel" data-testid="dag-panel">
      <header className="dag-header">
        <h3 className="dag-title">
          DAG EXECUTION PIPELINE
        </h3>
        <div className="dag-actions">
          {onNodesChange && (
            <button
              type="button"
              className="dag-add-btn"
              onClick={() =>
                onNodesChange([
                  ...nodes,
                  {
                    id: `n${nodes.length + 1}`,
                    engine: "math",
                    operation: "evaluate",
                    parameters: { expression: "1+1" },
                    dependencies: nodes.length ? [nodes[nodes.length - 1].id] : [],
                  },
                ])
              }
            >
              + NODE
            </button>
          )}
          <button
            type="button"
            disabled={busy || nodes.length === 0}
            onClick={run}
            data-testid="execute-pipeline"
            className="dag-run-btn"
          >
            {busy ? "RUNNING…" : "EXECUTE PIPELINE"}
          </button>
        </div>
      </header>

      {error && <p className="dag-error" data-testid="dag-error">{error}</p>}
      {nodes.length === 0 && <p className="dag-empty">No nodes yet.</p>}

      {onNodesChange && (
        <div className="dag-planner" role="group" aria-label="Plan this pipeline">
          <div className="dag-planner-row">
            <input
              type="text"
              data-testid="plan-input"
              className="dag-plan-input"
              value={planText}
              placeholder="Describe a pipeline — e.g. evaluate 2+3, then solve x + that = 10"
              aria-label="Natural language pipeline request"
              onChange={(e) => setPlanText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") plan();
              }}
              disabled={planning || busy}
            />
            <button
              type="button"
              data-testid="plan-button"
              className="dag-plan-btn"
              disabled={planning || busy || !planText.trim()}
              onClick={plan}
            >
              {planning ? "PLANNING…" : "PLAN"}
            </button>
          </div>
          {planNote && (
            <p className="dag-plan-status" data-testid="plan-note">
              <span className="dag-plan-label">{planNote.label}</span>
              {planNote.summary ? ` — ${planNote.summary}` : ""}
            </p>
          )}
          {planStream !== null && (
            <pre
              ref={streamRef}
              className="dag-plan-stream"
            >
              {planStream}
            </pre>
          )}
        </div>
      )}

      <ol className="dag-list">
        {nodes.map((node, index) => {
          const outcome = outcomeById.get(node.id);
          const status = outcome?.status ?? "pending";
          return (
            <li key={node.id} className="dag-item" data-testid={`dag-node-${node.id}`}>
              <div
                className={`dag-node-card ${statusStyle(
                  outcome ? status : "pending",
                )}`}
              >
                <div className="dag-node-info">
                  <span className="dag-node-id">{node.id}</span>
                  <span className="dag-node-arrow">→</span>
                  <span>{nodeTitle(node)}</span>
                  {node.dependencies && node.dependencies.length > 0 && (
                    <span className="dag-node-deps">
                      depends: {node.dependencies.join(", ")}
                    </span>
                  )}
                </div>
                <div className="dag-node-meta">
                  {outcome?.job_id && (
                    <span className="dag-node-job">
                      {outcome.job_id.slice(0, 8)}
                    </span>
                  )}
                  <span className="dag-node-status">
                    {outcome ? (NODE_STATUS_LABELS[status] ?? status.toUpperCase()) : "PENDING"}
                  </span>
                  {onNodesChange && editing !== node.id && (
                    <>
                      <button
                        type="button"
                        className="dag-edit-btn"
                        disabled={busy}
                        onClick={() => openEdit(node)}
                      >
                        EDIT
                      </button>
                      <button
                        type="button"
                        className="dag-remove-btn"
                        disabled={busy}
                        onClick={() => removeNode(node.id)}
                        aria-label={`Remove node ${node.id}`}
                      >
                        ✕
                      </button>
                    </>
                  )}
                </div>
              </div>
              {outcome?.errors && outcome.errors.length > 0 && (
                <p className="dag-node-error">
                  {outcome.errors[0].message}
                </p>
              )}
              {outcome && toArtifactList(outcome.artifacts).length > 0 && (
                <div className="dag-artifact-list">
                  {toArtifactList(outcome.artifacts).map((a) => (
                    <a
                      key={a.artifact_id}
                      href={getArtifactUrl(a.artifact_id)}
                      title={a.path}
                      className="dag-artifact"
                    >
                      {a.type}
                    </a>
                  ))}
                </div>
              )}
              {editing === node.id && draft && (
                <NodeEditor
                  draft={draft}
                  onDraft={setDraft}
                  engines={engines}
                  others={nodes
                    .filter((n) => n.id !== node.id)
                    .map((n) => ({ id: n.id, outcome: outcomeById.get(n.id) }))}
                  paramsParse={paramsParse}
                  paramsRef={paramsRef}
                  onToggleDep={toggleDep}
                  onInsertRef={insertRef}
                  onSave={saveEdit}
                  onCancel={() => {
                    setEditing(null);
                    setDraft(null);
                  }}
                />
              )}
              {index < nodes.length - 1 && <span aria-hidden className="dag-edge-arrow">↓</span>}
            </li>
          );
        })}
      </ol>

      {removeNote && (
        <p className="dag-remove-error">{removeNote}</p>
      )}
    </section>
  );
}

/**
 * The inline node editor (M15.3): engine and operation from the live
 * registry roster — or typed inputs when the roster is unavailable,
 * stated as such — JSON parameters whose parse failure is shown
 * verbatim, dependency toggles over the other nodes, and the
 * threaded-ref helper. The save button stays disabled until the payload
 * is actually valid; the graph is never silently corrupted.
 */
function NodeEditor({
  draft,
  onDraft,
  engines,
  others,
  paramsParse,
  paramsRef,
  onToggleDep,
  onInsertRef,
  onSave,
  onCancel,
}: {
  draft: EditorDraft;
  onDraft: (next: EditorDraft) => void;
  engines: EngineInfo[] | null | undefined;
  others: { id: string; outcome?: WorkflowNodeOutcome }[];
  paramsParse: ReturnType<typeof tryParseParams> | null;
  paramsRef: RefObject<HTMLTextAreaElement | null>;
  onToggleDep: (id: string) => void;
  onInsertRef: (ref: string) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  const engineRoster = Array.isArray(engines) ? engines : null;
  const opsForEngine =
    engineRoster?.find((e) => e.name === draft.engine)?.capabilities ?? [];

  return (
    <div className="dag-editor">
      <div className="dag-editor-row">
        <label className="dag-field">
          <span className="dag-field-label">
            ENGINE
          </span>
          {engineRoster ? (
            <select
              value={draft.engine}
              onChange={(e) => onDraft({ ...draft, engine: e.target.value })}
              className="dag-engine-select"
            >
              {!engineRoster.some((e) => e.name === draft.engine) && draft.engine && (
                <option value={draft.engine}>{draft.engine}</option>
              )}
              {engineRoster.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.name}
                </option>
              ))}
            </select>
          ) : (
            <>
              <input
                value={draft.engine}
                onChange={(e) => onDraft({ ...draft, engine: e.target.value })}
                className="dag-engine-input"
              />
              {!engineRoster && (
                <span className="dag-hint">
                  {engines === undefined
                    ? "loading engine roster…"
                    : "engine roster unavailable — type the engine name"}
                </span>
              )}
            </>
          )}
        </label>
        <label className="dag-field">
          <span className="dag-field-label">
            OPERATION
          </span>
          {engineRoster ? (
            <select
              value={draft.operation}
              onChange={(e) => onDraft({ ...draft, operation: e.target.value })}
              className="dag-operation-select"
            >
              {!opsForEngine.includes(draft.operation) && draft.operation && (
                <option value={draft.operation}>{draft.operation}</option>
              )}
              {opsForEngine.map((op) => (
                <option key={op} value={op}>
                  {op}
                </option>
              ))}
            </select>
          ) : (
            <input
              value={draft.operation}
              onChange={(e) => onDraft({ ...draft, operation: e.target.value })}
              className="dag-operation-input"
            />
          )}
        </label>
        <div className="dag-field">
          <span className="dag-field-label">
            DEPENDENCIES
          </span>
          <div className="dag-chip-list">
            {others.length === 0 ? (
              <span className="dag-hint">no other nodes</span>
            ) : (
              others.map((o) => {
                const on = draft.deps.includes(o.id);
                return (
                  <button
                    type="button"
                    key={o.id}
                    className={`dag-dep-chip ${on ? "is-active" : ""}`}
                    onClick={() => onToggleDep(o.id)}
                  >
                    {on ? "☑" : "☐"} {o.id}
                  </button>
                );
              })
            )}
          </div>
        </div>
      </div>

      <label className="dag-field dag-field-block">
        <span className="dag-field-label">
          PARAMETERS (JSON)
        </span>
        <textarea
          ref={paramsRef}
          value={draft.paramsText}
          onChange={(e) => onDraft({ ...draft, paramsText: e.target.value })}
          rows={4}
          spellCheck={false}
          className="dag-params-input"
        />
        {paramsParse && !paramsParse.ok && (
          <span className="dag-params-error">
            {paramsParse.error}
          </span>
        )}
      </label>

      <div className="dag-thread-section">
        <span className="dag-field-label">
          THREAD VALUES FORWARD — inserted at the caret
        </span>
        {others.length === 0 ? (
          <p className="dag-thread-none">
            no other nodes to thread from
          </p>
        ) : (
          <div className="dag-thread-groups">
            {others.map((o) => {
              const paths =
                o.outcome?.status === "completed"
                  ? collectResultPaths(o.outcome.result).slice(0, 4)
                  : [];
              return (
                <div key={o.id} className="dag-thread-group">
                  <button
                    type="button"
                    className="dag-thread-btn"
                    onClick={() => onInsertRef(`{node:${o.id}}.result.`)}
                    title={`insert {node:${o.id}}.result. at the caret`}
                  >
                    {`{node:${o.id}}.result.`}
                  </button>
                  {paths.map((p) => (
                    <button
                      type="button"
                      key={p}
                      className="dag-thread-path"
                      title={`observed last run: ${o.id}.result.${p}`}
                      onClick={() => onInsertRef(`{node:${o.id}}.result.${p}`)}
                    >
                      {o.id}.result.{p}
                    </button>
                  ))}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="dag-editor-actions">
        <button
          type="button"
          className="dag-cancel-btn"
          onClick={onCancel}
        >
          CANCEL
        </button>
        <button
          type="button"
          className="dag-save-btn"
          disabled={
            !paramsParse?.ok || !draft.engine.trim() || !draft.operation.trim()
          }
          onClick={onSave}
        >
          SAVE NODE
        </button>
      </div>
    </div>
  );
}
