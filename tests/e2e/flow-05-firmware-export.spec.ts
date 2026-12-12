import { expect, test } from '@playwright/test';
import { NATIVE_MODE } from './mode';
import { gotoWorkspace } from './helpers';
import { downloadBytes } from './helpers';

/**
 * Flow 5 — firmware result shown and source export works.
 *
 * RUN PIPELINE walks create → select MCU → configure UART → generate →
 * validate against the native engine, then BUILD stays an explicit second
 * action. The export assertion downloads a generated C++ source file.
 */
test.describe('Flow 5 — firmware pipeline and source export', { tag: NATIVE_MODE ? undefined : '@no-native' }, () => {
  test.beforeEach(async ({ page }) => {
    await gotoWorkspace(page);
    const panel = page.getByTestId('firmware-panel');
    await panel.scrollIntoViewIfNeeded();
    await expect(panel).toBeVisible();
  });

  test('pipeline produces validated sources and a real source download', async ({ page }) => {
    test.setTimeout(90_000);
    await page.getByTestId('firmware-name').fill('e2e_firmware_demo');
    await page.getByTestId('firmware-run').click();

    if (!NATIVE_MODE) {
      await expect(page.getByTestId('firmware-error')).toContainText(/unavailable|Trinity\.exe/i);
      return;
    }

    const spec = page.getByTestId('firmware-spec');
    await expect(spec).toBeVisible({ timeout: 60_000 });
    await expect(spec).toContainText('ESP32');
    await expect(spec).toContainText('VALIDATED');
    await expect(spec).toContainText('true');

    await expect(page.getByTestId('firmware-steps').locator('li')).toHaveCount(5);
    await expect(page.getByTestId('firmware-sources').locator('li')).toHaveCount(3);
    await expect(page.getByTestId('firmware-sources')).toContainText('main.cpp');
    await expect(page.getByTestId('firmware-error')).toHaveCount(0);

    const source = page.getByTestId('panel-artifact-firmware_source').first();
    await expect(source).toBeVisible();
    const [download] = await Promise.all([page.waitForEvent('download'), source.click()]);
    expect(download.suggestedFilename()).toMatch(/\.(c|h|cpp|hpp|ino)$/i);
    const bytes = await downloadBytes(download);
    expect(bytes.length).toBeGreaterThan(0);
  });

  test('invalid MCU pin fails the pipeline with the native message', async ({ page }) => {
    test.setTimeout(90_000);
    await page.getByTestId('firmware-name').fill('e2e_firmware_bad_pin');
    await page.getByTestId('firmware-pin-a').fill('GPIO99');
    await page.getByTestId('firmware-run').click();

    const error = page.getByTestId('firmware-error');
    await expect(error).toBeVisible({ timeout: 60_000 });
    if (NATIVE_MODE) {
      await expect(error).toContainText("Pin 'GPIO99' does not exist on ESP32");
      await expect(page.getByTestId('firmware-steps')).toContainText('configure_peripheral');
    } else {
      await expect(error).toContainText(/unavailable|Trinity\.exe/i);
    }

    await expect(page.getByTestId('firmware-run')).toBeEnabled();
    await expect(page.getByTestId('firmware-panel')).toBeVisible();
  });
});
