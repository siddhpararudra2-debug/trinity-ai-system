import fs from 'node:fs';
import path from 'node:path';

/**
 * Print the resolved mode before the first test and persist it for the
 * specs. Detection is the same rule the config uses: a file on disk is not
 * a working engine, so the backend's /api/health report is checked too when
 * the API is reachable here.
 */
export default async function globalSetup() {
  const repoRoot = path.resolve(__dirname, '..');
  const exe = path.join(
    repoRoot,
    'app',
    'native',
    'build',
    'release-vcpkg',
    'Release',
    'Trinity.exe',
  );
  const exists = fs.existsSync(exe);
  let mode: 'native' | 'no-native' = exists ? 'native' : 'no-native';
  let state = exists ? 'binary present' : 'binary absent';

  if (exists) {
    try {
      const response = await fetch(
        `${process.env.E2E_API_URL ?? 'http://127.0.0.1:3101/api'}/health`,
      );
      const health = (await response.json()) as {
        native?: { state?: string; detail?: string };
      };
      state = health.native?.state ?? 'unknown';
      if (state !== 'NATIVE_OK') mode = 'no-native';
    } catch {
      // The config starts the servers; global setup only reports mode.
    }
  }

  fs.writeFileSync(
    path.resolve(repoRoot, 'tests', 'e2e', '.mode.json'),
    JSON.stringify({ mode, state, exe: exists ? exe : null }, null, 2),
  );
  console.log(
    `[e2e] mode: ${mode} — ${state}${exists ? ` (${exe})` : ' (no Trinity.exe)'}`,
  );
}
