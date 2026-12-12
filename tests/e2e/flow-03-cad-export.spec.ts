import { expect, test } from '@playwright/test';
import { NATIVE_MODE } from './mode';
import { downloadBytes, fillText, gotoWorkspace, waitForPost } from './helpers';

/**
 * Flow 3 — CAD result shown and exportable.
 *
 * The success test does not trust the screen alone: it downloads all three
 * CAD artifacts and inspects the bytes and extensions. The failure test uses
 * a geometrically invalid request that the parser itself rejects.
 */
test.describe('Flow 3 — CAD result and export', { tag: NATIVE_MODE ? undefined : '@no-native' }, () => {
  test.beforeEach(async ({ page }) => {
    await gotoWorkspace(page);
  });

  test('geometry, triangles and STL/GLB/JSON downloads are real', async ({ page }) => {
    test.setTimeout(90_000);
    await fillText(page, 'requirement-input', 'Create a 50 mm quadcopter frame');

    const response = waitForPost(page, '/api/requirements/execute');
    await page.getByTestId('generate-requirement').click();
    expect((await response).ok()).toBeTruthy();

    await expect(page.getByTestId('geometry-viewer')).toContainText('GLB');
    const summary = page.getByTestId('geometry-summary');
    await expect(summary).toContainText(/\d+(\.\d+)? × \d+(\.\d+)? × \d+(\.\d+)? MM/);
    await expect(summary).toContainText(/TRIANGLES: [\d,]+/);
    await expect(summary).toContainText(/VALIDATED|VERIFIED/);

    const expectDownload = async (type: string, extension: RegExp) => {
      const link = page.getByTestId(`artifact-download-${type}`);
      await expect(link).toBeVisible();
      const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
      expect(download.suggestedFilename()).toMatch(extension);
      return downloadBytes(download);
    };

    const stl = await expectDownload('stl', /\.stl$/i);
    expect(stl.length).toBeGreaterThan(100);

    const glb = await expectDownload('glb', /\.glb$/i);
    expect(glb.subarray(0, 4).toString('ascii')).toBe('glTF');

    const jsonBytes = await expectDownload('json', /\.json$/i);
    const spec = JSON.parse(jsonBytes.toString('utf8')) as Record<string, unknown>;
    expect(spec).toBeTruthy();
    await expect(page.getByTestId('execution-error')).toHaveCount(0);
  });

  test('invalid geometry is refused without losing the viewer', async ({ page }) => {
    test.setTimeout(90_000);
    await fillText(page, 'requirement-input', 'Create a 0 mm quadcopter frame');

    const response = waitForPost(page, '/api/requirements/execute');
    await page.getByTestId('generate-requirement').click();
    expect((await response).status()).toBe(422);

    const error = page.getByTestId('execution-error');
    await expect(error).toBeVisible();
    await expect(error).toContainText('positive number of millimetres');
    await expect(page.getByTestId('geometry-viewer')).toContainText('AWAITING');
    await expect(page.getByTestId('generate-requirement')).toBeEnabled();
  });
});
