import { expect, test } from '@playwright/test';
import { gotoRecordPage, seedCadRecord } from './helpers';

const RECORD_ID = 'e2e_report_record';
const MISSING_ID = 'e2e_report_missing';

/**
 * Flow 7 — verification report display.
 *
 * LOAD / REFRESH pulls the stored record, the fresh inspect report and the
 * server-rendered HTML in one action. The assertions cover all three: the
 * verdict pill, the per-check evidence list, and the rendered report iframe.
 */
test.describe('Flow 7 — verification report', () => {
  test.setTimeout(90_000);

  test('stored record renders checks and the HTML report', async ({ page, request }) => {
    await seedCadRecord(request, RECORD_ID);

    await gotoRecordPage(page);
    await page.getByTestId('record-id-input').fill(RECORD_ID);
    await page.getByTestId('load-record').click();

    await expect(page.getByTestId('report-status')).toHaveText(/VERIFIED|WARNING|FAILED/);
    await expect(page.getByTestId('record-error')).toHaveCount(0);

    const checks = page.getByTestId('record-checks');
    await expect(checks).toContainText('PASS / FAIL + evidence');
    await expect(checks).toContainText('C00');
    await expect(checks).toContainText('C01');
    await expect(checks.locator('article').first()).toBeVisible();

    const report = page.getByTestId('verified-report');
    await expect(report).toBeVisible();
    const frame = page.frameLocator('[data-testid="verified-report"]');
    await expect(frame.locator('body')).toContainText(RECORD_ID);
    await expect(frame.locator('body')).toContainText('C01');
  });

  test('unknown record reports the refusal and keeps the page alive', async ({ page }) => {
    await gotoRecordPage(page);
    await page.getByTestId('record-id-input').fill(MISSING_ID);

    const response = page.waitForResponse(
      (res) =>
        res.request().method() === 'GET' &&
        new URL(res.url()).pathname.endsWith(`/api/projects/${MISSING_ID}`),
    );
    await page.getByTestId('load-record').click();
    expect((await response).status()).toBe(404);

    await expect(page.getByTestId('record-error')).toContainText(/no design record/i);
    await expect(page.getByTestId('report-status')).toHaveText('UNKNOWN');
    await expect(page.getByTestId('design-record-page')).toBeVisible();
    await expect(page.getByTestId('load-record')).toBeEnabled();
  });
});
