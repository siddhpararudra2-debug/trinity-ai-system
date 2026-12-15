'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { getArtifactUrl } from '@/lib/api/trinity';

const API = process.env.NEXT_PUBLIC_TRINITY_API_URL ?? 'http://localhost:8000/api';

type Project = {
  record_id: string;
  created_at?: string | null;
  updated_at?: string | null;
  app_version?: string | null;
  error?: string | null;
};
type Snapshot = {
  snapshot_id?: number | null;
  taken_at?: string | null;
  reason?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  app_version?: string | null;
  error?: string | null;
};
type Artifact = {
  artifact_id: string;
  job_id?: string | null;
  type: string;
  size_bytes: number;
  checksum: string;
  created_at?: string | null;
  path?: string;
};

async function json(response: Response): Promise<unknown> {
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

function bytes(size: number) { return `${(size / 1024).toFixed(1)} KB`; }

export default function SavedProjects() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [snapshots, setSnapshots] = useState<Record<string, Snapshot[]>>({});
  const [openSnapshots, setOpenSnapshots] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function refresh() {
    setBusy(true);
    setError(null);
    try {
      const [projectPayload, artifactPayload] = await Promise.all([
        json(await fetch(`${API}/projects`, { cache: 'no-store' })).then((v) => v as { projects?: Project[] }),
        json(await fetch(`${API}/artifacts?limit=200`, { cache: 'no-store' })).then((v) => v as Artifact[]),
      ]);
      setProjects(Array.isArray(projectPayload.projects) ? projectPayload.projects : []);
      setArtifacts(Array.isArray(artifactPayload) ? artifactPayload : []);
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not load projects'); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    let active = true;
    async function initial() {
      try {
        const [projectPayload, artifactPayload] = await Promise.all([
          json(await fetch(`${API}/projects`, { cache: 'no-store' })).then((v) => v as { projects?: Project[] }),
          json(await fetch(`${API}/artifacts?limit=200`, { cache: 'no-store' })).then((v) => v as Artifact[]),
        ]);
        if (!active) return;
        setProjects(Array.isArray(projectPayload.projects) ? projectPayload.projects : []);
        setArtifacts(Array.isArray(artifactPayload) ? artifactPayload : []);
      } catch (e) { if (active) setError(e instanceof Error ? e.message : 'Could not load projects'); }
    }
    void initial();
    return () => { active = false; };
  }, []);

  async function toggleSnapshots(recordId: string) {
    const nextOpen = !openSnapshots[recordId];
    setOpenSnapshots((current) => ({ ...current, [recordId]: nextOpen }));
    if (!nextOpen || snapshots[recordId]) return;
    try {
      const payload = await json(await fetch(`${API}/projects/${encodeURIComponent(recordId)}/snapshots`, { cache: 'no-store' })) as { snapshots?: Snapshot[] };
      setSnapshots((current) => ({ ...current, [recordId]: payload.snapshots ?? [] }));
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not load snapshots'); }
  }

  async function restore(recordId: string, snapshotId: number) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await json(await fetch(
        `${API}/projects/${encodeURIComponent(recordId)}/snapshots/${snapshotId}/restore`,
        { method: 'POST' },
      ));
      setMessage(`Restored ${recordId} snapshot ${snapshotId}.`);
      const history = await json(await fetch(`${API}/projects/${encodeURIComponent(recordId)}/snapshots`, { cache: 'no-store' })) as { snapshots?: Snapshot[] };
      setSnapshots((current) => ({ ...current, [recordId]: history.snapshots ?? [] }));
      await refresh();
    } catch (e) { setError(e instanceof Error ? e.message : 'Restore failed'); }
    finally { setBusy(false); }
  }

  return (
    <section className="section-sm" aria-labelledby="saved-projects-title">
      <div className="container" style={{ display: 'grid', gap: 24 }}>
        <div className="section-head">
          <div><p className="eyebrow">Saved projects</p><h2 id="saved-projects-title">Designs, snapshots, artifacts</h2></div>
          <button className="btn-generate" type="button" onClick={() => void refresh()} disabled={busy}>REFRESH</button>
        </div>
        {error && <p className="ws-error">{error}</p>}
        {message && <p className="ws-empty">{message}</p>}

        <section aria-label="Saved projects list">
          {projects.length === 0 ? <p className="ws-empty">No saved projects.</p> : (
            <table><thead><tr><th>record_id</th><th>created_at</th><th>updated_at</th><th>app_version</th><th>snapshots / restore</th><th>error</th></tr></thead>
              <tbody>{projects.map((project) => (
                <tr key={project.record_id}>
                  <td><Link href={`/designs/view?record=${encodeURIComponent(project.record_id)}`}>{project.record_id}</Link></td>
                  <td>{project.created_at ?? ''}</td><td>{project.updated_at ?? ''}</td><td>{project.app_version ?? ''}</td>
                  <td><button className="btn-generate" type="button" onClick={() => void toggleSnapshots(project.record_id)} disabled={busy}>SNAPSHOTS</button></td>
                  <td>{project.error ?? ''}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
          {Object.entries(snapshots).map(([recordId, rows]) => openSnapshots[recordId] && (
            <article className="ws-panel" key={recordId}>
              <h3>{recordId} snapshots</h3>
              {rows.length === 0 ? <p className="ws-empty">No snapshots.</p> : rows.map((snapshot, index) => (
                <div key={snapshot.snapshot_id ?? index} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', padding: 8 }}>
                  <span><b>#{snapshot.snapshot_id ?? 'unreadable'}</b></span>
                  <span>{snapshot.taken_at ?? snapshot.created_at ?? ''}</span>
                  <span>{snapshot.reason ?? ''}</span>
                  <span>{snapshot.error ?? ''}</span>
                  {snapshot.snapshot_id != null && !snapshot.error && (
                    <button className="btn-generate" type="button" onClick={() => void restore(recordId, snapshot.snapshot_id!)} disabled={busy}>
                      RESTORE
                    </button>
                  )}
                </div>
              ))}
            </article>
          ))}
        </section>

        <section aria-labelledby="artifact-catalog-title">
          <h2 id="artifact-catalog-title">Artifact catalog</h2>
          {artifacts.length === 0 ? <p className="ws-empty">No stored artifacts.</p> : (
            <div style={{ overflowX: 'auto' }}><table>
              <thead><tr><th>artifact_id</th><th>type</th><th>size</th><th>checksum</th><th>job_id</th><th>created_at</th><th>download</th></tr></thead>
              <tbody>{artifacts.map((artifact) => (
                <tr key={artifact.artifact_id}>
                  <td className="mono">{artifact.artifact_id}</td><td>{artifact.type}</td><td>{bytes(artifact.size_bytes)}</td>
                  <td className="mono">{artifact.checksum.slice(0, 16)}</td><td className="mono">{artifact.job_id ?? ''}</td>
                  <td>{artifact.created_at ?? ''}</td>
                  <td><a href={getArtifactUrl(artifact.artifact_id)} target="_blank" rel="noopener noreferrer">DOWNLOAD</a></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
        </section>
      </div>
    </section>
  );
}
