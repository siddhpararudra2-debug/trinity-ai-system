'use client';

import type { RunResponse, RunStepResult } from '@/lib/api/trinity';
import { getArtifactUrl } from '@/lib/api/trinity';
import { artifactFilename, runDocSummary, runStepSummary } from '@/lib/run-format';

export function primaryRunValidation(run: RunResponse): string | null {
  for (const step of run.steps) {
    if (step.validation?.status) return step.validation.status;
  }
  return null;
}

export function primaryRunStep(run: RunResponse): RunStepResult | null {
  return (
    run.steps.find((step) => step.status === 'completed' && step.engine === 'cad') ??
    run.steps.find((step) => step.status === 'completed') ??
    null
  );
}

export function runSummaryText(run: RunResponse): string {
  const lines = run.steps.map((step) => {
    const summary = runStepSummary(step);
    return summary ? `${step.id}: ${summary}` : `${step.id}: ${step.status}`;
  });
  return lines.length ? lines.join('\n') : run.answer;
}

export default function RunResultView({ run }: { run: RunResponse }) {
  const validationStatus = primaryRunValidation(run);
  return (
    <div
      className="run-result"
      data-testid="run-result"
      data-run-success={String(run.success)}
      data-run-template={run.template}
    >
      <div className="run-meta">
        {validationStatus && (
          <span
            className={`result-chip${validationStatus === 'FAILED' ? ' is-fail' : validationStatus === 'VERIFIED' || validationStatus === 'VALIDATED' ? ' is-ok' : ''}`}
            data-validation-status={validationStatus}
          >
            {validationStatus}
          </span>
        )}
        <span
          className={`result-chip${run.success ? ' is-ok' : ' is-fail'}`}
          data-run-status={run.success ? 'success' : 'completed_with_failures'}
        >
          {run.success ? 'SUCCESS' : 'COMPLETED WITH FAILURES'}
        </span>
        <span className="run-route">
          {run.engine}.{run.operation} · {run.template} · {run.mode}
        </span>
      </div>

      <p className="run-answer" data-testid="run-answer">{run.answer}</p>

      <ol className="run-steps" aria-label="Run steps">
        {run.steps.map((step) => {
          const summary = runStepSummary(step);
          return (
            <li
              key={step.id}
              className="run-step"
              data-testid={`run-step-${step.id}`}
              data-step-id={step.id}
              data-step-status={step.status}
              data-engine={step.engine}
            >
              <div className="run-step-head">
                <strong>{step.id}</strong>
                <span className="step-engine">{step.engine}.{step.operation}</span>
                <span className={`step-status${step.status === 'completed' ? ' is-ok' : step.status === 'failed' ? ' is-fail' : ''}`}>
                  {step.status}
                </span>
                {step.validation?.status && <span className="step-validation">{step.validation.status}</span>}
              </div>
              {summary && <p className="run-step-summary">{summary}</p>}
              {step.depends_on.length > 0 && (
                <p className="run-step-deps">depends on: {step.depends_on.join(', ')}</p>
              )}
              {step.errors.length > 0 && (
                <ul className="step-errors">
                  {step.errors.map((error, index) => (
                    <li key={index}>
                      <span className="error-code">{error.code ?? 'step_error'}</span> {error.message}
                    </li>
                  ))}
                </ul>
              )}
              <details className="run-step-details">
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
        <div className="run-files">
          <span className="run-section-label">FILES</span>
          <div className="artifact-links">
            {run.files.map((file) => (
              <a
                key={file.artifact_id}
                className="artifact-link"
                data-artifact-type={file.type}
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
        <div className="run-docs">
          <span className="run-section-label">DOCUMENTS</span>
          <ul>
            {run.docs.map((doc, index) => (
              <li key={index} data-doc-kind={doc.kind}>
                <strong>{doc.kind}</strong> {runDocSummary(doc)}
              </li>
            ))}
          </ul>
        </div>
      )}

      {run.errors.length > 0 && (
        <div className="run-errors" data-run-errors="true">
          <span className="run-section-label">ERRORS</span>
          <ul>
            {run.errors.map((error, index) => (
              <li key={index}>
                <span className="error-code">{error.code ?? 'run_error'}</span>{' '}
                {error.step_id ? `${error.step_id}: ` : ''}{error.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {Object.keys(run.calculations).length > 0 && (
        <details className="run-step-details run-calculations">
          <summary>calculations ({Object.keys(run.calculations).length})</summary>
          <pre>{JSON.stringify(run.calculations, null, 2)}</pre>
        </details>
      )}
    </div>
  );
}
