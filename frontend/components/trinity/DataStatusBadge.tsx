type DataStatusBadgeProps = {
  status?: string | null;
  testId?: string;
};

/**
 * Visible warning for G14/G15 data that is not fully verified.
 *
 * The API returns `VERIFIED`, `PARTIAL` or `UNVERIFIED_PLACEHOLDER`; only
 * `VERIFIED` data gets no badge. A missing status is treated as unknown and
 * also warns, so a UI mistake cannot silently present data as verified.
 */
export default function DataStatusBadge({
  status,
  testId = 'unverified-data-badge',
}: DataStatusBadgeProps) {
  if (status === 'VERIFIED') return null;

  return (
    <span
      data-testid={testId}
      title={`Data status: ${status ?? 'UNKNOWN'}`}
      style={{
        display: 'inline-block',
        marginLeft: 8,
        padding: '2px 8px',
        borderRadius: 999,
        border: '1px solid #b57e1a',
        background: '#fdf3e0',
        color: '#5f430c',
        fontSize: 12,
        fontWeight: 700,
        verticalAlign: 'middle',
      }}
    >
      Unverified data ({status ?? 'UNKNOWN'})
    </span>
  );
}
