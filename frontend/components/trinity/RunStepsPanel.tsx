'use client';

import type { RunResponse } from '@/lib/api/trinity';
import { getArtifactUrl } from '@/lib/api/trinity';
import { artifactFilename, runDocSummary, runStepSummary } from '@/lib/run-format';

export default function RunStepsPanel({ run }: { run: RunResponse | null }) {
  if (!run) return null;

  const calculationKeys = Object.keys(run.calculations);

  return (
    <section
      className="run-panel-section"
      id="run-result"
      data-testid="run-panel"
      data-run-success={String(run.success)}
      data-run-template={run.template}
      aria-labelledby="run-panel-title"
    >
      <div className="container">
        <div className="section-label">06 / RUN STEPS · PROMPT → ENGINE → VERIFY</div>
        <div className="run-panel-head">
          <div>
            <h2 id="run-panel-title">One prompt. Every step, result and file.</h2>
            <p className="run-panel-route">
              {run.engine}.{run.operation} · {run.template} · {run.mode}
            </p>
          </div>
          <div className="run-panel-status">
            <span className={`run-panel-chip${run.success ? ' is-ok' : ' is-fail'}`}>
              {run.success ? 'SUCCESS' : 'COMPLETED WITH FAILURES'}
            </span>
          </div>
        </div>

        <p className="run-panel-answer" data-testid="run-answer">{run.answer}</p>

        <ol className="run-panel-steps" aria-label="Run steps">
          {run.steps.map((step) => {
            const summary = runStepSummary(step);
            return (
              <li
                key={step.id}
                className="run-panel-step"
                data-testid={`run-step-${step.id}`}
                data-step-id={step.id}
                data-step-status={step.status}
                data-engine={step.engine}
              >
                <div className="run-panel-step-head">
                  <strong>{step.id}</strong>
                  <span className="run-panel-engine">{step.engine}.{step.operation}</span>
                  <span className={`run-panel-step-status${step.status === 'completed' ? ' is-ok' : step.status === 'failed' ? ' is-fail' : ''}`}>
                    {step.status}
                  </span>
                  {step.validation?.status && (
                    <span className="run-panel-validation">{step.validation.status}</span>
                  )}
                </div>
                {summary && <p className="run-panel-step-summary">{summary}</p>}
                {step.depends_on.length > 0 && (
                  <p className="run-panel-step-deps">depends on: {step.depends_on.join(', ')}</p>
                )}
                {step.errors.length > 0 && (
                  <ul className="run-panel-step-errors">
                    {step.errors.map((error, index) => (
                      <li key={index}>
                        <code>{error.code ?? 'step_error'}</code> {error.message}
                      </li>
                    ))}
                  </ul>
                )}
                <details className="run-panel-details">
                  <summary>parameters &amp; result</summary>
                  <pre>{JSON.stringify({
                    job_id: step.job_id,
                    parameters: step.parameters,
                    result: step.result,
                    validation: step.validation,
                  }, null, 2)}</pre>
                </details>
              </li>
            );
          })}
        </ol>

        {run.files.length > 0 && (
          <div className="run-panel-files">
            <span className="run-panel-label">FILES</span>
            <div className="run-panel-file-links">
              {run.files.map((file, index) => (
                <a
                  key={file.artifact_id}
                  className="run-panel-file-link artifact-link"
                  data-artifact-type={file.type}
                  data-testid={`run-file-${file.type}${index > 0 ? `-${index}` : ''}`}
                  href={getArtifactUrl(file.artifact_id)}
                  download={artifactFilename(file)}
                  title={file.path}
                >
                  {file.type.toUpperCase()} · {artifactFilename(file)}
                </a>
              ))}
            </div>
          </div>
        )}

        {run.docs.length > 0 && (
          <div className="run-panel-docs">
            <span className="run-panel-label">DOCUMENTS</span>
            <ul>
              {run.docs.map((doc, index) => (
                <li key={index} data-doc-kind={doc.kind ?? ''}>
                  <strong>{doc.kind ?? 'document'}</strong> {runDocSummary(doc)}
                </li>
              ))}
            </ul>
          </div>
        )}

        {run.errors.length > 0 && (
          <div className="run-panel-errors" data-run-errors="true">
            <span className="run-panel-label">ERRORS</span>
            <ul>
              {run.errors.map((error, index) => (
                <li key={index}>
                  <code>{error.code ?? 'run_error'}</code>{' '}
                  {error.step_id ? `${error.step_id}: ` : ''}{error.message}
                </li>
              ))}
            </ul>
          </div>
        )}

        {calculationKeys.length > 0 && (
          <details className="run-panel-details run-panel-calculations">
            <summary>calculations ({calculationKeys.length})</summary>
            <pre>{JSON.stringify(run.calculations, null, 2)}</pre>
          </details>
        )}
      </div>
    </section>
  );
}
