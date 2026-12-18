'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { apiErrorMessage, executeEngine, TRINITY_API_URL as API, type TrinityResult } from '@/lib/api/trinity';
import DataStatusBadge from '@/components/trinity/DataStatusBadge';
import FixInspectExplain from '@/components/trinity/FixInspectExplain';

type CheckStatus = 'PASS' | 'WARN' | 'FAIL';
type Check = {
  check_id: string;
  name: string;
  status: CheckStatus;
  reason: string;
  location?: string;
  evidence?: unknown;
  hint?: string;
};
type Report = {
  record_id?: string;
  overall_status: 'VERIFIED' | 'WARNING' | 'FAILED' | string;
  checks: Check[];
  status_counts?: Record<string, number>;
  data_status?: string;
};
type DesignRecord = Record<string, unknown> & { record_id?: string };

async function readJson(response: Response): Promise<unknown> {
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(apiErrorMessage(payload, response.status));
  }
  return payload;
}

function checkTone(status: CheckStatus) {
  if (status === 'PASS') return 'is-pass';
  if (status === 'FAIL') return 'is-failed';
  return 'is-warning';
}

export default function DesignRecordPage() {
  // No hardcoded default id; when empty the page shows an empty state
  // with actions to pick a saved project or build from engines.
  const [recordId, setRecordId] = useState('');
  const [record, setRecord] = useState<DesignRecord | null>(null);
  const [recordDraft, setRecordDraft] = useState('');
  const [report, setReport] = useState<Report | null>(null);
  const [reportHtml, setReportHtml] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const pageRef = useRef<HTMLElement | null>(null);

  const load = useCallback(async (id = recordId) => {
    if (!id.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const encoded = encodeURIComponent(id.trim());
      const [stored, checked, rendered] = await Promise.all([
        readJson(await fetch(`${API}/projects/${encoded}`, { cache: 'no-store' })).then((v) => v as DesignRecord),
        readJson(await fetch(`${API}/projects/${encoded}/inspect`, { cache: 'no-store' })).then((v) => v as Report),
        fetch(`${API}/projects/${encoded}/report`, { cache: 'no-store' }).then(async (response) => {
          if (!response.ok) return '';
          return response.text();
        }),
      ]);
      setRecord(stored);
      setRecordDraft(JSON.stringify(stored, null, 2));
      setReport(checked);
      setReportHtml(rendered);
    } catch (e) {
      setRecord(null);
      setReport(null);
      setReportHtml('');
      setError(e instanceof Error ? e.message : 'Could not load design record');
    } finally {
      setBusy(false);
    }
  }, [recordId]);

  useEffect(() => {
    // E2E hydration marker: interactions before this attribute exists would
    // run against the server shell without React handlers.
    pageRef.current?.setAttribute('data-hydrated', 'true');
    // Initial async record load; user-driven refreshes use `load`.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load(recordId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Show empty state when there is no record id.
  if (!recordId.trim()) {
    return (
      <main ref={pageRef} className="section-sm" data-testid="design-record-page">
        <div className="container" style={{ display: 'grid', gap: 24 }}>
          <header>
            <p className="eyebrow">Design record</p>
            <h1>From real engine output to a verified report</h1>
            <p className="lede">
              No saved record found. You can <a href="/app/projects">pick a saved project</a>,
              or <button className="btn-generate" data-testid="build-from-engines-empty" disabled={busy} onClick={() => void buildFromEngines()}>
                BUILD FROM ENGINES
              </button> to create a new design from CAD + PCB + firmware engine results.
            </p>
          </header>
        </div>
      </main>
    );
  }

  async function saveEditedRecord() {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const edited = JSON.parse(recordDraft) as DesignRecord;
      edited.record_id = recordId.trim();
      const saved = await readJson(await fetch(`${API}/projects/${encodeURIComponent(recordId.trim())}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(edited),
      })) as DesignRecord;
      setRecord(saved);
      setRecordDraft(JSON.stringify(saved, null, 2));
      setMessage('Saved edited fields; checks re-run from stored truth.');
      await load(recordId);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save edited record');
    } finally {
      setBusy(false);
    }
  }

  async function buildFromEngines() {
    if (busy) return;
    const id = recordId.trim() || 'workflow_record';
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const cad: TrinityResult = await executeEngine('cad', 'generate', {
        type: 'quadcopter_frame',
        parameters: {},
        outputs: ['json'],
      });
      const pcb: TrinityResult = await executeEngine('pcb', 'generate', {
        width_mm: 50,
        height_mm: 40,
        components: [],
      });
      const firmwareCreate: TrinityResult = await executeEngine('firmware', 'create', {
        name: id,
        mcu: 'ESP32-WROOM-32',
      });
      // The native bridge _resolve_inputs threads ``project`` across firmware steps
      // (create → select_mcu → configure → generate → validate).  Extract the project
      // from the create result and pass it through every subsequent firmware operation.
      let project =
        (firmwareCreate.result as Record<string, unknown> | undefined)?.project ??
        {};

      const firmwareSelected: TrinityResult = await executeEngine('firmware', 'select_mcu', {
        project,
        mcu: 'ESP32-WROOM-32',
      });
      project =
        (firmwareSelected.result as Record<string, unknown> | undefined)?.project ??
        project;

      const firmwareGenerated: TrinityResult = await executeEngine('firmware', 'generate', {
        project,
        mcu: 'ESP32-WROOM-32',
        project_id: id,
        features: [],
        pins: [],
      });
      const jobs = [cad, pcb, firmwareCreate, firmwareGenerated];
      const built = await readJson(await fetch(`${API}/projects/from-engine-results`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ record_id: id, jobs, save: true }),
      })) as DesignRecord;
      setRecordId(id);
      setRecord(built);
      setRecordDraft(JSON.stringify(built, null, 2));
      setMessage('Built and saved a DesignRecord from real CAD + PCB + firmware engine results.');
      await load(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not build from engines');
    } finally {
      setBusy(false);
    }
  }

  const checks = report?.checks ?? [];
  const failed = checks.filter((check) => check.status === 'FAIL');
  const passed = checks.filter((check) => check.status === 'PASS');
  const warned = checks.filter((check) => check.status === 'WARN');

  return (
    <main ref={pageRef} className="section-sm" data-testid="design-record-page">
      <div className="container" style={{ display: 'grid', gap: 24 }}>
        <header>
          <p className="eyebrow">Design record</p>
          <h1>From real engine output to a verified report</h1>
          <p className="lede">
            Inspect every check, its evidence and suggested hint; review a fresh report; edit stored
            fields; or build a record from CAD + PCB + firmware. Prompt → verified report needs no
            direct API calls.
          </p>
        </header>

        <section className="ws-panel" aria-label="Record selection">
          <div className="ws-form">
            <label className="ws-field">
              <span>RECORD ID</span>
              <input
                className="ws-input"
                data-testid="record-id-input"
                value={recordId}
                onChange={(event) => setRecordId(event.target.value)}
                disabled={busy}
              />
            </label>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="btn-generate" data-testid="load-record" type="button" onClick={() => void load()} disabled={busy || !recordId.trim()}>
                LOAD / REFRESH
              </button>
              <button className="btn-generate" data-testid="build-from-engines" type="button" onClick={() => void buildFromEngines()} disabled={busy}>
                BUILD FROM ENGINES
              </button>
              <button className="btn-generate" data-testid="save-record" type="button" onClick={() => void saveEditedRecord()} disabled={busy || !recordDraft.trim()}>
                SAVE EDITED FIELDS
              </button>
            </div>
          </div>
        </section>

        {error && <p className="ws-error" data-testid="record-error">{error}</p>}
        {message && <p className="ws-empty" data-testid="record-message">{message}</p>}

        <section aria-labelledby="record-checks-title" data-testid="record-checks">
          <div className="section-head">
            <div>
              <p className="eyebrow">Checks</p>
              <h2 id="record-checks-title">PASS / FAIL + evidence</h2>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
              <span className={`status-pill ${report?.overall_status === 'VERIFIED' ? 'is-pass' : 'is-failed'}`} data-testid="report-status">
                {report?.overall_status ?? 'UNKNOWN'}
              </span>
              {report && <DataStatusBadge status={report.data_status} testId="verification-data-status" />}
            </div>
          </div>
          <p className="ws-empty">
            {report?.overall_status === 'VERIFIED'
              ? 'VERIFIED report — every implemented check passed.'
              : `Not VERIFIED: ${failed.length} FAIL, ${warned.length} WARN, ${passed.length} PASS.`}
          </p>
          {report && report.data_status !== 'VERIFIED' && (
            <p className="ws-empty" data-testid="verification-data-warning">
              Unverified data: parts pricing and fabrication capabilities are {report.data_status ?? 'UNKNOWN'}. No check
              verdict above consumes them; any price or fab choice that relies on them is not verified.
            </p>
          )}
          <div style={{ display: 'grid', gap: 10, marginTop: 16 }}>
            {checks.map((check) => (
              <article className="ws-panel" key={check.check_id}>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <b>{check.check_id}</b>
                  <span className={checkTone(check.status)}>{check.status}</span>
                  <span className="mono">{check.name}</span>
                </div>
                <p>{check.reason}</p>
                {check.location && <p className="mono">Location: {check.location}</p>}
                {check.hint && <p><b>Suggested rule / hint:</b> {check.hint}</p>}
                <details>
                  <summary>Evidence</summary>
                  <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                    {JSON.stringify(check.evidence ?? {}, null, 2)}
                  </pre>
                </details>
              </article>
            ))}
            {checks.length === 0 && <p className="ws-empty">No checks loaded.</p>}
          </div>
        </section>

        <FixInspectExplain recordId={recordId} />

        <section aria-labelledby="verified-report-title">
          <h2 id="verified-report-title">VERIFIED report</h2>
          {reportHtml ? (
            <iframe title="Rendered verified report" data-testid="verified-report" srcDoc={reportHtml} sandbox="" style={{ width: '100%', minHeight: 520, border: '1px solid var(--trinity-gray)' }} />
          ) : (
            <p className="ws-empty">No rendered report loaded.</p>
          )}
        </section>

        <section aria-labelledby="edit-record-title">
          <h2 id="edit-record-title">Edit record fields</h2>
          <p className="ws-empty">
            Edit any stored field, save, and checks are recomputed from disk. `record_id` is locked to
            the selected record. Save uses `PUT /api/projects/record_id`.
          </p>
          <textarea
            value={recordDraft}
            onChange={(event) => setRecordDraft(event.target.value)}
            disabled={busy}
            spellCheck={false}
            style={{ width: '100%', minHeight: 360, fontFamily: 'monospace', fontSize: 12 }}
          />
        </section>

        {record && (
          <section aria-label="Raw record">
            <h2>Stored record</h2>
            <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(record, null, 2)}</pre>
          </section>
        )}
      </div>
    </main>
  );
}
