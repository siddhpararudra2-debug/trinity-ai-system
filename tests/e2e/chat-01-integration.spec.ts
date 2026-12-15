import { expect, test, type Page } from '@playwright/test';
import { downloadBytes } from './helpers';

/**
 * The standalone chat UI is the front door ("/") and every reply comes from
 * the real planner/execute path. These tests drive the browser, never the
 * API directly, so a passing run proves the HTML, compiled JS, same-origin
 * API base, job polling and artifact links all work together.
 */

async function sendChat(page: Page, message: string): Promise<void> {
  const input = page.getByRole('textbox', { name: 'Message' });
  await input.fill(message);
  await page.getByRole('button', { name: 'Send message' }).click();
  await expect(page.locator('.typing')).toHaveCount(0, { timeout: 90_000 });
}

test.describe('Chat UI integration', () => {
  test('CAD request renders a planner result and downloads a real STL', async ({ page }) => {
    test.setTimeout(120_000);
    await page.goto('/');
    await expect(page.locator('.chat-dock')).toBeVisible();

    await sendChat(page, 'Create a 50 mm quadcopter frame');

    const assistant = page.locator('.message-row.assistant').last();
    await expect(assistant).toContainText(/quadcopter frame/i);
    await expect(assistant.locator('.result-chip[data-validation-status]')).toContainText(
      /VALIDATED|VERIFIED/,
    );

    const stl = assistant.locator('.artifact-link[data-artifact-type="stl"]');
    await expect(stl).toBeVisible();
    const [download] = await Promise.all([page.waitForEvent('download'), stl.click()]);
    expect(download.suggestedFilename()).toMatch(/\.stl$/i);
    const bytes = await downloadBytes(download);
    // The CAD engine writes a binary STL: an 80-byte header, a uint32 triangle
    // count, then 50 bytes per triangle. Assert that real layout instead of the
    // ASCII "solid" prefix, which binary STLs do not carry.
    expect(bytes.length).toBeGreaterThan(84);
    expect(bytes.toString('utf8', 0, 7)).toBe('trinity');
    const triangles = bytes.readUInt32LE(80);
    expect(triangles).toBeGreaterThan(0);
    expect(bytes.length).toBe(84 + triangles * 50);
  });

  test('a failed request is shown as a backend error bubble', async ({ page }) => {
    test.setTimeout(90_000);
    await page.goto('/');

    await sendChat(page, 'make me a sandwich');

    const error = page.locator('.message-row[data-error="true"]');
    await expect(error).toBeVisible();
    await expect(error.locator('.error-code')).toContainText(/request_validation_error/i);
    await expect(error).toContainText(/No deterministic V1 parser matched this requirement/i);
    await expect(page.locator('.typing')).toHaveCount(0);
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeEnabled();
  });

  test('placeholder parts data renders the Unverified data badge', async ({ page }) => {
    test.setTimeout(90_000);
    await page.goto('/');

    await sendChat(page, 'Create a PCB with esp32 and led 60 x 40 mm');

    const assistant = page.locator('.message-row.assistant').last();
    await expect(assistant).toContainText(/PCB with 2 components/i);
    const badge = assistant.locator('.data-badge');
    await expect(badge).toHaveText('Unverified data');
    await expect(badge).toHaveAttribute('data-data-status', 'UNVERIFIED_PLACEHOLDER');
  });

  test('the three workspace links open real pages under /app', async ({ page }) => {
    test.setTimeout(90_000);
    const destinations = [
      { name: 'Projects', path: '/app/projects', heading: /Every output carries/i },
      { name: 'Designs', path: '/app/designs/view', heading: /From real engine output/i },
      { name: 'Parts & fabs', path: '/app/parts-and-fabs', heading: /Parts, priced BOM/i },
    ];

    for (const destination of destinations) {
      await page.goto('/');
      await page.getByRole('button', { name: 'Open settings' }).click();
      const link = page.getByRole('link', { name: destination.name });
      await expect(link).toHaveAttribute('href', destination.path);

      const documentResponse = page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === destination.path &&
          response.request().resourceType() === 'document',
      );
      await link.click();
      expect((await documentResponse).status()).toBe(200);
      await page.waitForURL(`**${destination.path}`);
      await expect(page.locator('h1')).toContainText(destination.heading);
    }
  });
});
