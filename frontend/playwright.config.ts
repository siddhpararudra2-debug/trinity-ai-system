import { defineConfig, devices } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/**
 * Trinity E2E configuration.
 *
 * The suite deliberately uses its own ports (8011 / 3101) so it never
 * attaches to a developer's running stack: reuseExistingServer is false and
 * the health checks must answer on these ports before any test starts.
 *
 * Native mode is detected once, here, from the shipped Win64 binary. The
 * backend is told to use it through TRINITY_NATIVE_EXEC; when the binary is
 * absent the variable is blank, the registry keeps the scaffold engines and
 * the bridge tests assert the truthful capability refusal instead.
 */

const repoRoot = path.resolve(__dirname, '..');
const nativeExe = path.join(
  repoRoot,
  'app',
  'native',
  'build',
  'release-vcpkg',
  'Release',
  'Trinity.exe',
);
export const nativeMode = fs.existsSync(nativeExe);

const apiPort = 8011;
const webPort = 3101;
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const webOrigin = `http://127.0.0.1:${webPort}`;
const python = process.env.PYTHON || 'python';

const backendEnv: Record<string, string> = {
  ...process.env as Record<string, string>,
  TRINITY_ENV: 'development',
  TRINITY_AUTH_ENABLED: 'false',
  TRINITY_CORS_ORIGINS: webOrigin,
  TRINITY_NATIVE_EXEC: nativeMode ? nativeExe : '',
  // No credentials and no real model: blanking these keeps the adapter
  // unavailable, so stream-plan uses the labeled deterministic-router path.
  LLM_BASE_URL: '',
  TRINITY_MODEL_ENDPOINT: '',
  TRINITY_MODEL_NAME: '',
  LLM_PROVIDER: '',
  TRINITY_MODEL_PROVIDER: '',
  MODEL_PROVIDER: '',
  OPENAI_API_KEY: '',
  ANTHROPIC_API_KEY: '',
};

const frontendEnv: Record<string, string> = {
  ...process.env as Record<string, string>,
  NEXT_PUBLIC_TRINITY_API_URL: `${apiOrigin}/api`,
  NEXT_TELEMETRY_DISABLED: '1',
};

export default defineConfig({
  testDir: path.resolve(repoRoot, 'tests', 'e2e'),
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  globalSetup: path.resolve(__dirname, 'global-setup.ts'),
  outputDir: path.resolve(__dirname, 'test-results'),
  reporter: [
    ['list'],
    ['html', { outputFolder: path.resolve(__dirname, 'playwright-report'), open: 'never' }],
  ],
  use: {
    baseURL: webOrigin,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
    actionTimeout: 15_000,
    navigationTimeout: 60_000,
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    {
      command: `${python} -m uvicorn src.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: repoRoot,
      url: `${apiOrigin}/api/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
      env: backendEnv,
    },
    {
      command: `npm run dev -- --hostname 127.0.0.1 --port ${webPort}`,
      cwd: path.join(repoRoot, 'frontend'),
      url: webOrigin,
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
      env: frontendEnv,
    },
  ],
});
