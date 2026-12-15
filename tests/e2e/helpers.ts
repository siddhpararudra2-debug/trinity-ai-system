import fs from 'node:fs/promises';
import { expect, type APIRequestContext, type Download, type Page } from '@playwright/test';

export const API_URL = process.env.E2E_API_URL ?? 'http://127.0.0.1:3101/api';

/**
 * Replace a field's whole value. Playwright's fill() appends to this
 * controlled textarea instead of replacing it (the default example text
 * survives), so select first and verify the value actually landed.
 */
export async function fillText(page: Page, testId: string, text: string): Promise<void> {
  const field = page.getByTestId(testId);
  await field.click();
  await field.press('ControlOrMeta+a');
  await field.fill(text);
  await expect(field).toHaveValue(text);
}

export type EngineJob = Record<string, unknown> & {
  success?: boolean;
  engine?: string;
  operation?: string;
};

/** Open the workspace and wait until React has hydrated the command bar. */
export async function gotoWorkspace(page: Page): Promise<void> {
  await page.goto('/app');
  await expect(page.getByTestId('requirement-input')).toHaveAttribute('data-hydrated', 'true');
}

/** Open the stored-record page after hydration (its inputs are client-only). */
export async function gotoRecordPage(page: Page): Promise<void> {
  await page.goto('/app/designs/view');
  await expect(page.getByTestId('design-record-page')).toHaveAttribute('data-hydrated', 'true');
}

/** Run one real engine operation through POST /api/execute. */
export async function executeEngine(
  request: APIRequestContext,
  engine: string,
  operation: string,
  parameters: Record<string, unknown> = {},
): Promise<EngineJob> {
  const response = await request.post(`${API_URL}/execute`, {
    data: { engine, operation, parameters },
  });
  expect(response.ok(), `POST /execute ${engine}.${operation}`).toBeTruthy();
  return (await response.json()) as EngineJob;
}

/**
 * Persist a real CAD-only DesignRecord so Inspect and the verification
 * report have stored truth to load. The record is intentionally incomplete:
 * the checks then show real PASS / WARN / FAIL content instead of a tailored
 * all-green fixture.
 */
export async function seedCadRecord(
  request: APIRequestContext,
  recordId: string,
): Promise<void> {
  const cad = await executeEngine(request, 'cad', 'generate', {
    type: 'quadcopter_frame',
    parameters: {},
    outputs: ['json'],
  });
  expect(cad.success).toBe(true);

  const built = await request.post(`${API_URL}/projects/from-engine-results`, {
    data: { record_id: recordId, jobs: [cad], save: true },
  });
  expect(built.ok(), `seed record ${recordId}`).toBeTruthy();
}

/** Read a Playwright download to bytes and assert it is not empty. */
export async function downloadBytes(download: Download): Promise<Buffer> {
  const file = await download.path();
  expect(file, 'download path').toBeTruthy();
  const bytes = await fs.readFile(file as string);
  expect(bytes.length).toBeGreaterThan(0);
  return bytes;
}

/** Wait for the next POST response for one API path. */
export function waitForPost(page: import('@playwright/test').Page, suffix: string) {
  return page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname.endsWith(suffix),
  );
}
