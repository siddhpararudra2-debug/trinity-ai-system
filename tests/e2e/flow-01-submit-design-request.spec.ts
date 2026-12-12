import { expect, test } from '@playwright/test';
import { NATIVE_MODE } from './mode';
import { fillText, gotoWorkspace, waitForPost } from './helpers';

/**
 * Flow 1 — submit a natural-language design request.
 *
 * The command bar must turn the request into the one result envelope the
 * whole workspace renders: specification values, validation verdict and a
 * job id. The failure case must surface the router's real refusal without
 * losing the command bar.
 */
test.describe('Flow 1 — submit a design request', { tag: NATIVE_MODE ? undefined : '@no-native' }, () => {
  test.beforeEach(async ({ page }) => {
    await gotoWorkspace(page);
  });

  test('valid requirement renders specification, validation and job id', async ({ page }) => {
    test.setTimeout(90_000);
    await fillText(page, 'requirement-input', 'Create a 50 mm quadcopter frame');

    const response = waitForPost(page, '/api/requirements/execute');
    await page.getByTestId('generate-requirement').click();
    const resolved = await response;
    expect(resolved.ok()).toBeTruthy();

    const spec = page.getByTestId('spec-panel');
    await expect(spec).toContainText('ENGINEERING SPECIFICATION');
    await expect(spec).toContainText('LIVE RESULT');
    await expect(spec).toContainText('Overall Size');
    await expect(spec).toContainText('50');
    await expect(spec).toContainText(/JOB [0-9a-f]{8}/);

    await expect(page.getByTestId('validation-panel')).toContainText(/VALIDATED|VERIFIED/);
    await expect(page.getByTestId('execution-error')).toHaveCount(0);
  });

  test('unparseable requirement shows the real refusal and stays usable', async ({ page }) => {
    test.setTimeout(90_000);
    await fillText(page, 'requirement-input', 'make me a sandwich');

    const response = waitForPost(page, '/api/requirements/execute');
    await page.getByTestId('generate-requirement').click();
    const resolved = await response;
    expect(resolved.status()).toBe(422);

    const error = page.getByTestId('execution-error');
    await expect(error).toBeVisible();
    await expect(error).toContainText('EXECUTION INTERRUPTED');
    await expect(error).toContainText('No deterministic V1 parser matched this requirement');

    // The app did not crash or wedge: the pinned request surface is intact.
    await expect(page.getByTestId('requirement-input')).toBeEnabled();
    await expect(page.getByTestId('generate-requirement')).toBeEnabled();
    await expect(page.getByTestId('spec-panel')).toContainText('AWAITING');
  });
});
