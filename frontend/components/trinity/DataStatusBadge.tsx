type DataStatusBadgeProps = {
  status?: string | null;
  testId?: string;
};

/**
 * Visible warning for G14/G15 data that is not fully verified.
 *
 * The API returns `VERIFIED`, `PARTIAL`, `UNVERIFIED_PLACEHOLDER` or `DEMO`.
 * With the shipped `.env.dummy` default (`TRINITY_DEMO_DATA=1`), the status is
 * `DEMO` and this badge renders `DEMO DATA (synthetic)`. When `TRINITY_DEMO_DATA`
 * is removed and real `data/g14.json`/`g15.json` are absent, it falls back to
 * `UNVERIFIED_PLACEHOLDER` and renders `Unverified data (...)`. Only `VERIFIED`
 * data gets no badge; missing status warns so a UI mistake cannot masquerade
 * as verified.
 */
export default function DataStatusBadge({
  status,
  testId = 'unverified-data-badge',
}: DataStatusBadgeProps) {
  if (status === 'VERIFIED') return null;

  const isDemo = status === 'DEMO';
  return (
    <span
      data-testid={testId}
      title={`Data status: ${status ?? 'UNKNOWN'}`}
      style={{
        display: 'inline-block',
        marginLeft: 8,
        padding: '2px 8px',
        borderRadius: 999,
        border: `1px solid ${isDemo ? '#7a5ea8' : '#b57e1a'}`,
        background: isDemo ? '#f2ecf8' : '#fdf3e0',
        color: isDemo ? '#4a2f73' : '#5f430c',
        fontSize: 12,
        fontWeight: 700,
        verticalAlign: 'middle',
      }}
    >
      {isDemo ? 'DEMO DATA (synthetic)' : `Unverified data (${status ?? 'UNKNOWN'})`}
    </span>
  );
}
