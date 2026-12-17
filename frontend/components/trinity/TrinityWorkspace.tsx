'use client';

import { useState } from 'react';
import type { ExecutionStage, RunResponse, TrinityResult } from '@/lib/api/trinity';
import EngineeringCommand from './EngineeringCommand';
import RunStepsPanel from './RunStepsPanel';
import SpecificationPanel from './SpecificationPanel';
import GeometryViewer from './GeometryViewer';
import ValidationPanel from './ValidationPanel';
import ArtifactPanel from './ArtifactPanel';
import BridgedEngines from './BridgedEngines';
import DagRunPanel from './DagRunPanel';
import type { WorkflowNodeSpec } from './DagRunPanel';
import AgentPanel from './AgentPanel';
import BackendStatus from './BackendStatus';

const DEFAULT_DAG: WorkflowNodeSpec[] = [
  {
    id: 'eval',
    engine: 'math',
    operation: 'evaluate',
    parameters: { expression: '2+3' },
    dependencies: [],
  },
  {
    id: 'solve',
    engine: 'math',
    operation: 'solve',
    parameters: { expression: 'x + {node:eval}.result.result = 10' },
    dependencies: ['eval'],
  },
];

/**
 * The whole workspace: a pinned command bar over one scroll region. The
 * scroll region is here rather than in the page so the pinned/scrollable
 * split stays with the thing that owns the layout — page.tsx just renders
 * this and the app shell.
 */
export default function TrinityWorkspace() {
  const [result, setResult] = useState<TrinityResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stage, setStage] = useState<ExecutionStage>('idle');
  const [run, setRun] = useState<RunResponse | null>(null);
  const [dagNodes, setDagNodes] = useState<WorkflowNodeSpec[]>(DEFAULT_DAG);

  const handleResult = (r: TrinityResult | null, e: string | null) => {
    setResult(r);
    setError(e);
  };

  return (
    <>
      <EngineeringCommand onResult={handleResult} onStageChange={setStage} onRun={setRun} />

      <div className="app-scroll">
        {/* LIVE RESULT — spec | viewer | validation */}
        <section className="live-section" id="live-result" aria-labelledby="live-result-title">
          <div className="container">
            <div className="section-label">03 / LIVE RESULT — 04 / VALIDATION</div>
            <div className="systems-head" style={{ marginBottom: 32 }}>
              <div>
                <h2 id="live-result-title">Specification. Geometry. Verdict.</h2>
                <BackendStatus style={{ marginTop: 10, color: 'var(--trinity-gray)' }} />
              </div>
              <p className="lede">
                One envelope: <span className="mono">result</span> ·{' '}
                <span className="mono">artifacts</span> ·{' '}
                <span className="mono">validation</span> ·{' '}
                <span className="mono">job_id</span>. No faked engineering data.
                {stage !== 'idle' && stage !== 'complete' ? (
                  <span style={{ display: 'inline-flex', marginLeft: 8, padding: '4px 8px', border: '1px solid #1A1A1A', background: '#F2F2F2', color: '#1A1A1A', fontFamily: 'var(--font-mono-plex), monospace', fontSize: '0.62rem', letterSpacing: '0.08em' }}>
                    {stage.toUpperCase()}
                  </span>
                ) : null}
              </p>
            </div>

            <div className="live-grid">
              <SpecificationPanel result={result} />
              <GeometryViewer result={result} />
              <ValidationPanel result={result} />
            </div>
          </div>
        </section>

        <ArtifactPanel result={result} error={error} />

        <RunStepsPanel run={run} />

        <section className="container" style={{ paddingBottom: 48 }}>
          <DagRunPanel nodes={dagNodes} onNodesChange={setDagNodes} />
        </section>

        <section className="container" style={{ paddingBottom: 48 }}>
          <AgentPanel />
        </section>

        <BridgedEngines />
      </div>
    </>
  );
}
