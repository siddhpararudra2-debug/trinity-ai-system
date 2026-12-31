'use client';

import { useEffect, useRef, useState } from 'react';
import {
  getEngines,
  runPrompt,
  STAGE_LABELS,
  type ExecutionStage,
  type RunResponse,
  type TrinityResult,
} from '@/lib/api/trinity';

type Props = {
  onResult: (result: TrinityResult | null, error: string | null) => void;
  onStageChange?: (stage: ExecutionStage) => void;
  onRun?: (run: RunResponse | null) => void;
};

function adaptRunResult(run: RunResponse): TrinityResult | null {
  const completed = run.steps.filter((step) => step.status === 'completed');
  const primary = completed.find((step) => step.engine === 'cad') ?? completed[0] ?? null;
  if (!primary) return null;
  const validation = primary.validation ?? run.steps.find((step) => step.validation)?.validation ?? null;
  return {
    success: true,
    engine: primary.engine,
    operation: primary.operation,
    result: primary.result as TrinityResult['result'],
    artifacts: run.files.length ? run.files : primary.artifacts,
    validation,
    errors: [],
    job_id: primary.job_id || run.steps.find((step) => step.job_id)?.job_id || '',
  };
}

const EXAMPLES = [
  'Create a 50 mm quadcopter frame',
  'Create a 75 mm quadcopter frame',
  'Create a 60 mm drone frame',
];

const STAGES: ExecutionStage[] = ['analyzing', 'building', 'validating'];

export default function EngineeringCommand({ onResult, onStageChange, onRun }: Props) {
  const [text, setText] = useState('Create a 50 mm quadcopter frame');
  const [stage, setStage] = useState<ExecutionStage>('idle');
  const [busy, setBusy] = useState(false);
  const [runMode, setRunMode] = useState('inspect');
  const [runEngine, setRunEngine] = useState('');
  const [engines, setEngines] = useState<string[]>([]);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const setStaged = (s: ExecutionStage) => {
    setStage(s);
    onStageChange?.(s);
  };

  useEffect(() => {
    // The E2E suite waits for this marker before typing: Next serves the
    // shell before React hydrates, and a pre-hydration keystroke would not
    // reach the controlled state.
    textareaRef.current?.setAttribute('data-hydrated', 'true');
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  useEffect(() => {
    let alive = true;
    void getEngines().then((list) => {
      if (!alive) return;
      const names = (list ?? []).map((engine) => engine.name).filter(Boolean);
      if (!names.includes('literature')) names.push('literature');
      setEngines(names);
    });
    return () => { alive = false; };
  }, []);

  async function run() {
    if (!text.trim() || busy) return;
    setBusy(true);
    onResult(null, null);
    onRun?.(null);
    setStaged('analyzing');

    // Simulate staged UI while awaiting single fetch
    let idx = 0;
    const tick = () => {
      if (idx < STAGES.length - 1) {
        idx += 1;
        setStaged(STAGES[idx]);
        timerRef.current = setTimeout(tick, 520);
      }
    };
    timerRef.current = setTimeout(tick, 520);

    try {
      const run = await runPrompt(text.trim(), { mode: runMode, engine: runEngine || undefined });
      if (timerRef.current) clearTimeout(timerRef.current);
      setStaged('complete');
      const result = adaptRunResult(run);
      onResult(result, null);
      onRun?.(run);
      // keep complete briefly then idle
      setTimeout(() => setStaged('idle'), 2400);
    } catch (e) {
      if (timerRef.current) clearTimeout(timerRef.current);
      setStaged('idle');
      onResult(null, e instanceof Error ? e.message : 'Unable to execute request');
    } finally {
      setBusy(false);
    }
  }

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      run();
    }
  };

  const charCount = text.length;

  return (
    <section className="command-section" id="workspace" aria-labelledby="command-title">
      <div className="container">
        <div className="section-label">01 / REQUIREMENT ENGINE</div>
        <div className="command-head">
          <div>
            <h2 id="command-title">Describe what you want to build.</h2>
          </div>
          <p className="lede">
            Natural language → structured spec. The deterministic router maps your
            intent onto the CAD IR without a model in the loop.
          </p>
        </div>

        <div className="command-console" aria-busy={busy}>
          <div className="command-top">
            <strong>REQUIREMENT</strong>
            <span>TRINITY ENGINE · NATURAL LANGUAGE → ENGINEERING SPEC</span>
          </div>

          <div className="command-input-wrap">
            <label htmlFor="trinity-requirement" className="telemetry" style={{ display: 'block', marginBottom: 10 }}>
              ENGINEERING REQUIREMENT — V1 PARSER
            </label>
            <textarea
              id="trinity-requirement"
              ref={textareaRef}
              data-testid="requirement-input"
              className="command-textarea"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Create a 50 mm quadcopter frame with 2 mm arms…"
              rows={3}
              maxLength={1000}
              spellCheck={false}
              aria-describedby="char-count command-hint"
            />
            <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 10, fontFamily: 'var(--font-mono-plex), monospace', fontSize: '0.62rem', color: 'var(--trinity-gray)', letterSpacing: '0.06em' }}>
              <span id="char-count">{charCount} / 1000</span>
              <span id="command-hint" style={{ opacity: busy ? 0.35 : 0.6 }}>⌘ + ENTER to generate</span>
            </div>

            <div className="command-history" role="group" aria-label="Example requirements">
              {EXAMPLES.map((ex) => (
                <button key={ex} className="history-chip" onClick={() => setText(ex)} type="button" disabled={busy}>
                  {ex}
                </button>
              ))}
            </div>

            <div className="command-run-options" role="group" aria-label="Run options">
              <label className="command-run-option">
                <span>MODE</span>
                <select
                  data-testid="mode-select"
                  aria-label="Mode"
                  title="Run mode"
                  value={runMode}
                  onChange={(e) => setRunMode(e.target.value)}
                  disabled={busy}
                >
                  <option value="inspect">Inspect</option>
                </select>
              </label>
              <label className="command-run-option">
                <span>ENGINE</span>
                <select
                  data-testid="engine-select"
                  aria-label="Engine"
                  title="Explicit engine, or Auto (router)"
                  value={runEngine}
                  onChange={(e) => setRunEngine(e.target.value)}
                  disabled={busy}
                >
                  <option value="">Auto (router)</option>
                  {engines.map((engine) => (
                    <option key={engine} value={engine}>{engine}</option>
                  ))}
                </select>
              </label>
            </div>

            <div className="stages-bar" aria-hidden="true">
              {STAGES.map((s) => (
                <i
                  key={s}
                  className={
                    stage === s ? 'is-active' : stage === 'complete' || (stage !== 'idle' && STAGES.indexOf(s) < STAGES.indexOf(stage)) ? 'is-done' : ''
                  }
                />
              ))}
            </div>
          </div>

          <div className="command-bottom">
            <div className="command-meta">
              <span>
                <i style={{ width: 6, height: 6, borderRadius: '50%', background: busy ? 'var(--trinity-blue)' : 'var(--green)', display: 'inline-block' }} />
                {STAGE_LABELS[stage]}
              </span>
              <span>TRINITY / V1</span>
              <span style={{ opacity: 0.5 }}>DETERMINISTIC CORE</span>
            </div>
            <div className="command-actions">
              <span className="kbd-hint" aria-hidden="true">⌘ ENTER</span>
              <button className="btn-generate" data-testid="generate-requirement" onClick={run} disabled={busy} type="button" aria-busy={busy} aria-live="polite">
                {busy ? STAGE_LABELS[stage] : 'GENERATE →'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
