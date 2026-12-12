'use client';

import { useState } from 'react';

import { apiErrorMessage } from '@/lib/api/trinity';

const API = process.env.NEXT_PUBLIC_TRINITY_API_URL ?? 'http://localhost:8000/api';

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
  overall_status: string;
  checks: Check[];
};
type Proposal = {
  patches?: Array<Record<string, unknown>>;
  unfixed_ids?: string[];
  needs_manual_change?: Array<{
    check_id: string;
    status: string;
    reason: string;
    meaning?: string;
    safe_change?: string | boolean | null;
    no_safe_change_reason?: string;
  }>;
};
type Applied = {
  before?: { overall_status?: string; fail_count?: number; warn_count?: number };
  after?: { overall_status?: string; fail_count?: number; warn_count?: number };
  diff?: Record<string, unknown>;
  made_worse?: boolean;
  restore_snapshot_id?: number;
};
type Mode = 'inspect' | 'fix' | 'explain';

async function requestJson(response: Response): Promise<unknown> {
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(apiErrorMessage(payload, response.status));
  }
  return payload;
}

function statusClass(status: CheckStatus) {
  return status === 'PASS' ? 'is-pass' : status === 'FAIL' ? 'is-failed' : 'is-warning';
}

export default function FixInspectExplain({ recordId }: { recordId: string }) {
  const [mode, setMode] = useState<Mode>('inspect');
  const [report, setReport] = useState<Report | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [applied, setApplied] = useState<Applied | null>(null);
  const [restored, setRestored] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const id = encodeURIComponent(recordId.trim());
  const findings = (report?.checks ?? []).filter((check) => check.status !== 'PASS');
  const failing = findings.filter((check) => check.status === 'FAIL');
  const patches = proposal?.patches ?? [];
  const restoreSnapshotId = applied?.restore_snapshot_id;

  async function inspect() {
    if (!id || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await requestJson(await fetch(`${API}/projects/${id}/inspect`, { cache: 'no-store' })) as Report;
      setReport(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Inspect failed');
    } finally {
      setBusy(false);
    }
  }

  async function chooseMode(next: Mode) {
    setMode(next);
    setError(null);
    setRestored(null);
    if (next === 'inspect' || next === 'explain') await inspect();
    if (next === 'fix') await inspect();
  }

  async function propose() {
    if (!id || busy) return;
    setBusy(true);
    setError(null);
    setRestored(null);
    try {
      const before = await requestJson(await fetch(`${API}/projects/${id}/inspect`, { cache: 'no-store' })) as Report;
      setReport(before);
      const next = await requestJson(await fetch(`${API}/fix/propose/${id}`, { method: 'POST' })) as Proposal;
      setProposal(next);
      setApplied(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Fix proposal failed');
    } finally {
      setBusy(false);
    }
  }

  async function applyPatch(patch: Record<string, unknown>) {
    if (!id || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await requestJson(await fetch(`${API}/fix/apply/${id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      })) as Applied;
      setApplied(next);
      const refreshed = await requestJson(await fetch(`${API}/projects/${id}/inspect`, { cache: 'no-store' })) as Report;
      setReport(refreshed);
      setProposal(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Fix apply failed');
    } finally {
      setBusy(false);
    }
  }

  async function restore() {
    if (!id || !restoreSnapshotId || busy) return;
    setBusy(true);
    setError(null);
    try {
      await requestJson(await fetch(`${API}/fix/restore/${id}?snapshot_id=${restoreSnapshotId}`, { method: 'POST' }));
      const refreshed = await requestJson(await fetch(`${API}/projects/${id}/inspect`, { cache: 'no-store' })) as Report;
      setReport(refreshed);
      setRestored(`Restored snapshot ${restoreSnapshotId}; re-checked from restored stored record.`);
      setApplied(null);
      setProposal(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Restore failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="ws-panel" data-testid="fix-inspect-panel" aria-labelledby="fix-inspect-explain-title">
      <div className="section-head">
        <div>
          <p className="eyebrow">Fix / Inspect / Explain</p>
          <h2 id="fix-inspect-explain-title">Deterministic check findings</h2>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {(['inspect', 'fix', 'explain'] as Mode[]).map((name) => (
            <button
              key={name}
              data-testid={`${name}-mode`}
              className="btn-generate"
              type="button"
              disabled={busy || !id}
              onClick={() => void chooseMode(name)}
            >
              {name.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="ws-error" data-testid="inspect-error">{error}</p>}
      {restored && <p className="ws-empty">{restored}</p>}

      {mode === 'inspect' && (
        <div aria-label="Inspect read-only findings" data-testid="inspect-findings" style={{ marginTop: 16, display: 'grid', gap: 8 }}>
          <p className="ws-empty">Read-only findings. Inspecting never proposes, applies, restores, or mutates a record.</p>
          {!report && <p className="ws-empty">No findings loaded.</p>}
          {report && (
            <p data-testid="inspect-summary"><b>{report.overall_status}</b> · {findings.length} finding(s); PASS checks remain unchanged.</p>
          )}
          {findings.map((check) => (
            <article key={check.check_id} className="ws-panel" data-testid={`inspect-check-${check.check_id}`}>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <b>{check.check_id}</b>
                <span className={statusClass(check.status)}>{check.status}</span>
                <span>{check.name}</span>
              </div>
              <p>{check.reason}</p>
              {check.location && <p className="mono">{check.location}</p>}
              <details><summary>Evidence</summary><pre>{JSON.stringify(check.evidence ?? {}, null, 2)}</pre></details>
            </article>
          ))}
          {report && findings.length === 0 && <p className="ws-empty">All checks PASS; no findings.</p>}
        </div>
      )}

      {mode === 'explain' && (
        <div aria-label="Explain rule or hint per failing check" style={{ marginTop: 16, display: 'grid', gap: 8 }}>
          <p className="ws-empty">Which rule or hint applies to each failing check.</p>
          {failing.map((check) => (
            <article key={check.check_id} className="ws-panel">
              <h3>{check.check_id} · {check.name}</h3>
              <p><b>Rule verdict:</b> {check.status}; {check.reason}</p>
              <p><b>Suggested rule / hint:</b> {check.hint || `No repo-owned FIX_HINTS entry for ${check.check_id}; inspect evidence.`}</p>
              {check.location && <p><b>Location:</b> {check.location}</p>}
              <details><summary>Evidence</summary><pre>{JSON.stringify(check.evidence ?? {}, null, 2)}</pre></details>
            </article>
          ))}
          {failing.length === 0 && <p className="ws-empty">No failing checks; no hints required.</p>}
        </div>
      )}

      {mode === 'fix' && (
        <div aria-label="Fix propose apply restore" style={{ marginTop: 16, display: 'grid', gap: 8 }}>
          <button className="btn-generate" type="button" onClick={() => void propose()} disabled={busy || !id}>
            PROPOSE FIXES
          </button>
          <div className="compare">
            <div className="compare-row compare-head"><div>Side</div><div>Status</div><div>Details</div></div>
            <div className="compare-row"><div>Before</div><div>{applied?.before?.overall_status ?? report?.overall_status ?? '—'}</div><div>FAIL {applied?.before?.fail_count ?? findings.length} · WARN {applied?.before?.warn_count ?? '—'}</div></div>
            <div className="compare-row"><div>After</div><div>{applied?.after?.overall_status ?? 'Propose + apply first'}</div><div>{applied?.after ? `FAIL ${applied.after.fail_count} · WARN ${applied.after.warn_count}` : 'No mutation yet'}</div></div>
          </div>
          {applied?.made_worse && <p className="ws-error">Made worse: FAIL count increased; restore the snapshot.</p>}
          {applied?.diff && <details open><summary>Diff</summary><pre>{JSON.stringify(applied.diff, null, 2)}</pre></details>}

          {patches.map((patch, index) => (
            <article className="ws-panel" key={`${String(patch.check_id ?? 'patch')}-${index}`}>
              <h3>{String(patch.check_id ?? `patch-${index}`)} · {String(patch.op ?? '')}</h3>
              <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(patch, null, 2)}</pre>
              <button className="btn-generate" type="button" onClick={() => void applyPatch(patch)} disabled={busy}>
                APPLY
              </button>
            </article>
          ))}
          {(proposal?.needs_manual_change ?? []).map((manual) => (
            <article className="ws-panel" key={`manual-${manual.check_id}`}>
              <h3>{manual.check_id} · needs manual change</h3>
              <p><b>Reason:</b> {manual.reason}</p>
              {manual.meaning && <p><b>Meaning:</b> {manual.meaning}</p>}
              {manual.safe_change && <p><b>Safe automatic change:</b> {String(manual.safe_change)}</p>}
              {manual.no_safe_change_reason && <p><b>No safe automatic change:</b> {manual.no_safe_change_reason}</p>}
            </article>
          ))}
          {(proposal?.unfixed_ids ?? []).length > 0 && (
            <p className="ws-empty">Unfixed checks: {(proposal?.unfixed_ids ?? []).join(', ')}</p>
          )}
          <button className="btn-generate" type="button" onClick={() => void restore()} disabled={busy || !restoreSnapshotId}>
            RESTORE{restoreSnapshotId ? ` SNAPSHOT ${restoreSnapshotId}` : ''}
          </button>
        </div>
      )}
    </section>
  );
}
