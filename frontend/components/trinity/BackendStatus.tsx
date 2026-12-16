'use client';

import { useEffect, useState, type CSSProperties } from 'react';
import { getBackendHealth, type BackendHealth } from '@/lib/api/trinity';

type Props = {
  className?: string;
  style?: CSSProperties;
};

/**
 * Visible connectivity/native indicator backed by GET /api/health.
 * A failed fetch is shown as offline; it never assumes the backend is up.
 */
export default function BackendStatus({ className, style }: Props) {
  const [health, setHealth] = useState<BackendHealth | null | undefined>(undefined);

  useEffect(() => {
    let alive = true;
    const load = () => {
      void getBackendHealth().then((next) => {
        if (alive) setHealth(next);
      });
    };
    load();
    const timer = window.setInterval(load, 30_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const label =
    health === undefined
      ? 'CHECKING BACKEND…'
      : health === null
        ? 'BACKEND OFFLINE'
        : `BACKEND ONLINE · ${health.native?.state ?? 'NATIVE_UNKNOWN'}`;
  const dot = health === undefined ? '#b57e1a' : health === null ? '#c0392b' : '#1f8a4c';
  const title =
    health?.native?.detail
      ? `${health.service ?? 'Trinity API'} ${health.version ?? ''} · ${health.native.detail}`.trim()
      : health === null
        ? 'GET /api/health did not answer'
        : 'Checking GET /api/health';

  return (
    <span
      className={className}
      data-testid="backend-status"
      data-backend-state={health === undefined ? 'checking' : health === null ? 'offline' : 'online'}
      title={title}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 6,
        fontFamily: 'var(--font-mono-plex), monospace',
        fontSize: '0.62rem',
        letterSpacing: '0.08em',
        ...style,
      }}
    >
      <i aria-hidden="true" style={{ width: 6, height: 6, borderRadius: '50%', background: dot, display: 'inline-block' }} />
      {label}
    </span>
  );
}
