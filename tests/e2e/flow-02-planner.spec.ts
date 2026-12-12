import { expect, test } from '@playwright/test';
import { NATIVE_MODE } from './mode';
import { gotoWorkspace } from './helpers';

/**
 * Flow 2 — router + planner produce a visible plan.
 *
 * With no model attached (the credential-free mode this suite runs), PLAN
 * must use the labeled deterministic router and load executable nodes. Text
 * the router cannot map must end as a visible honest refusal, not a plan.
 */
test.describe('Flow 2 — plan from the deterministic router', { tag: NATIVE_MODE ? undefined : '@no-native' }, () => {
  test.beforeEach(async ({ page }) => {
    await gotoWorkspace(page);
    await expect(page.getByTestId('plan-input')).toBeVisible();
  });

  test('PLAN loads labeled router nodes for a supported request', async ({ page }) => {
    test.setTimeout(90_000);
    await page.getByTestId('plan-input').fill('Create a 50 mm quadcopter frame');

    const response = page.waitForResponse(
      (res) =>
        res.request().method() === 'POST' &&
        new URL(res.url()).pathname.endsWith('/api/intelligence/stream-plan'),
    );
    await page.getByTestId('plan-button').click();
    expect((await response).ok()).toBeTruthy();

    const note = page.getByTestId('plan-note');
    await expect(note).toContainText('PLAN FROM DETERMINISTIC ROUTER');
    await expect(note).toContainText('NO MODEL ATTACHED');
    await expect(page.getByTestId('dag-node-n1')).toContainText('cad');
    await expect(page.getByTestId('dag-node-n1')).toContainText('generate');
    await expect(page.getByTestId('dag-error')).toHaveCount(0);
  });

  test('unsupported planning text is refused visibly and remains editable', async ({ page }) => {
    test.setTimeout(90_000);
    await page.getByTestId('plan-input').fill('zzzzz nonsense');

    const response = page.waitForResponse(
      (res) =>
        res.request().method() === 'POST' &&
        new URL(res.url()).pathname.endsWith('/api/intelligence/stream-plan'),
    );
    await page.getByTestId('plan-button').click();
    expect((await response).ok()).toBeTruthy();

    const note = page.getByTestId('plan-note');
    await expect(note).toContainText('PLAN REFUSED');
    await expect(note).toContainText('request_validation_error');
    await expect(note).toContainText('No deterministic V1 parser matched this requirement');

    await expect(page.getByTestId('plan-input')).toBeEnabled();
    await expect(page.getByTestId('plan-button')).toBeEnabled();
  });
});
