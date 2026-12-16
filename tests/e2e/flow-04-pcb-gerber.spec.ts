import { expect, test } from '@playwright/test';
import { NATIVE_MODE } from './mode';
import { gotoWorkspace } from './helpers';
import { downloadBytes } from './helpers';

/**
 * Flow 4 — PCB result shown and Gerber export works.
 *
 * The native export writes a KiCad board plus the standard two-layer Gerber
 * and drill set. The UI now pins both: the KiCad file and every Gerber/drill
 * artifact. The test downloads a copper layer and checks its RS-274X header.
 */
test.describe('Flow 4 — PCB and Gerber export', { tag: NATIVE_MODE ? undefined : '@no-native' }, () => {
  test.beforeEach(async ({ page }) => {
    await gotoWorkspace(page);
    const panel = page.getByTestId('pcb-panel');
    await panel.scrollIntoViewIfNeeded();
    await expect(panel).toBeVisible();
  });

  const waitForOperation = (page: import('@playwright/test').Page, operation: string) =>
    page.waitForResponse((res) => {
      if (res.request().method() !== 'POST' || !new URL(res.url()).pathname.endsWith('/api/engines/pcb')) {
        return false;
      }
      const body = res.request().postDataJSON() as { operation?: string } | null;
      return body?.operation === operation;
    });

  test('board generates, validates and exports Gerber + KiCad files', async ({ page }) => {
    test.setTimeout(90_000);
    await expect(page.getByTestId('pcb-generate')).toBeVisible();

    if (!NATIVE_MODE) {
      await page.getByTestId('pcb-generate').click();
      await expect(page.getByTestId('pcb-error')).toContainText(/unavailable|Trinity\.exe/i);
      return;
    }

    await page.getByTestId('pcb-width').fill('50');
    await page.getByTestId('pcb-height').fill('40');
    await page.getByTestId('pcb-components').selectOption('esp32+regulator');

    let response = waitForOperation(page, 'generate');
    await page.getByTestId('pcb-generate').click();
    expect((await response).ok()).toBeTruthy();
    await expect(page.getByTestId('pcb-summary')).toContainText('2 COMPONENTS');
    await expect(page.getByTestId('pcb-nets')).toContainText('3V3');
    await expect(page.getByTestId('pcb-nets')).toContainText('GND');

    response = waitForOperation(page, 'validate');
    await page.getByTestId('pcb-validate').click();
    expect((await response).ok()).toBeTruthy();
    await expect(page.getByTestId('pcb-summary')).toContainText(/ALL \d+ RULES PASSED/);

    response = waitForOperation(page, 'export');
    await page.getByTestId('pcb-export').click();
    expect((await response).ok()).toBeTruthy();
    await expect(page.getByTestId('pcb-summary')).toContainText('KICAD EXPORTED');
    await expect(page.getByTestId('pcb-summary')).toContainText(/GERBER\/DRILL FILES/);

    const copper = page.getByTestId('pcb-gerber-F_Cu');
    await expect(copper).toBeVisible();
    const [gerberDownload] = await Promise.all([
      page.waitForEvent('download'),
      copper.click(),
    ]);
    expect(gerberDownload.suggestedFilename()).toMatch(/\.gtl$/i);
    const gerber = await downloadBytes(gerberDownload);
    expect(gerber.toString('utf8')).toContain('%FSLAX');

    const kicad = page.getByTestId('pcb-kicad-download');
    await expect(kicad).toBeVisible();
    const [kicadDownload] = await Promise.all([
      page.waitForEvent('download'),
      kicad.click(),
    ]);
    expect(kicadDownload.suggestedFilename()).toMatch(/\.kicad_pcb$/i);
    const board = await downloadBytes(kicadDownload);
    expect(board.toString('utf8')).toContain('(kicad_pcb');
  });

  test('negative board size is refused and the form remains usable', async ({ page }) => {
    test.setTimeout(90_000);
    await expect(page.getByTestId('pcb-generate')).toBeVisible();

    await page.getByTestId('pcb-width').fill('-5');
    const response = waitForOperation(page, 'generate');
    await page.getByTestId('pcb-generate').click();
    expect((await response).ok()).toBeTruthy();

    if (NATIVE_MODE) {
      await expect(page.getByTestId('pcb-error')).toContainText('Board width and height must be positive');
    } else {
      await expect(page.getByTestId('pcb-error')).toContainText(/unavailable|Trinity\.exe/i);
    }
    await expect(page.getByTestId('pcb-generate')).toBeEnabled();
    await expect(page.getByTestId('pcb-width')).toHaveValue('-5');
  });
});
