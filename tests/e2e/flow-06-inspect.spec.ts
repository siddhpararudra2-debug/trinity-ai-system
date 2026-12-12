import { expect, test } from '@playwright/test';
import { gotoRecordPage, seedCadRecord } from './helpers';

const RECORD_ID = 'e2e_inspect_record';
const MISSING_ID = 'e2e_inspect_missing';

/**
 * Flow 6 — Inspect mode output.
 *
 * A real stored record is seeded from a CAD engine result, loaded through
 * the page, then INSPECT is asked for read-only findings. The empty/missing
 * record path must show the API's 404 detail without crashing the page.
 */
test.describe('Flow 6 — Inspect mode', () => {
  test.setTimeout(90_000);

  test('INSPECT renders check findings and the overall verdict', async ({ page, request }) => {
    await seedCadRecord(request, RECORD_ID);

    await gotoRecordPage(page);
    await page.getByTestId('record-id-input').fill(RECORD_ID);
    await page.getByTestId('load-record').click();

    await expect(page.getByTestId('report-status')).toHaveText(/VERIFIED|WARNING|FAILED/);
    await expect(page.getByTestId('record-error')).toHaveCount(0);

    await page.getByTestId('inspect-mode').click();
    const summary = page.getByTestId('inspect-summary');
    await expect(summary).toBeVisible();
    await expect(summary).toContainText(/VERIFIED|WARNING|FAILED/);
    await expect(summary).toContainText(/\d+ finding\(s\)/);

    const findings = page.locator('[data-testid^="inspect-check-"]');
    expect(await findings.count()).toBeGreaterThan(0);
    await expect(page.getByTestId('inspect-error')).toHaveCount(0);
  });

  test('unknown record shows the 404 detail and leaves the page usable', async ({ page }) => {
    await gotoRecordPage(page);
    await page.getByTestId('record-id-input').fill(MISSING_ID);
    await page.getByTestId('inspect-mode').click();

    const error = page.getByTestId('inspect-error');
    await expect(error).toBeVisible();
    await expect(error).toContainText(/no design record/i);
    await expect(page.getByTestId('design-record-page')).toBeVisible();
    await expect(page.getByTestId('inspect-mode')).toBeEnabled();
  });
});
