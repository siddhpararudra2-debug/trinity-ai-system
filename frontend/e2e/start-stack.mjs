/**
 * Start the single-origin E2E stack: build the Next.js static export, then
 * let FastAPI serve both the chat UI at "/" and that export at "/app".
 *
 * Playwright's webServer starts before globalSetup, so the build has to
 * happen here rather than in the test setup. The build is intentionally
 * repeated on every run: these tests exist to catch a broken export, and
 * reusing a stale out/ directory would hide exactly that regression.
 */

import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..');
const frontendDir = path.join(repoRoot, 'frontend');
const python = process.env.PYTHON || 'python';
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';
const port = process.env.TRINITY_API_PORT || '3101';

function run(command, args, cwd, env) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd,
      env,
      stdio: 'inherit',
      shell: process.platform === 'win32' && command.endsWith('.cmd'),
    });
    child.on('error', reject);
    child.on('exit', (code, signal) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} ${args.join(' ')} exited ${code ?? signal}`));
    });
  });
}

const buildEnv = {
  ...process.env,
  TRINITY_STATIC_EXPORT: '1',
  NEXT_PUBLIC_TRINITY_API_URL: '/api',
  NEXT_TELEMETRY_DISABLED: '1',
};

try {
  console.log('[e2e-stack] building static export');
  await run(npm, ['run', 'build'], frontendDir, buildEnv);
} catch (error) {
  console.error(`[e2e-stack] build failed: ${error.message}`);
  process.exit(1);
}

const serverEnv = {
  ...process.env,
  TRINITY_UI_DIR: path.join(frontendDir, 'out'),
  TRINITY_CHAT_UI_DIR: path.join(repoRoot, 'chat-ui'),
};

console.log(`[e2e-stack] starting uvicorn on 127.0.0.1:${port}`);
const server = spawn(
  python,
  ['-m', 'uvicorn', 'src.main:app', '--host', '127.0.0.1', '--port', port],
  { cwd: repoRoot, env: serverEnv, stdio: 'inherit' },
);

let stopping = false;
function shutdown(signal) {
  if (stopping) return;
  stopping = true;
  console.log(`[e2e-stack] ${signal}: stopping uvicorn`);
  server.kill(signal === 'SIGINT' ? 'SIGINT' : 'SIGTERM');
  setTimeout(() => process.exit(0), 5000).unref();
}

process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));

server.on('error', (error) => {
  console.error(`[e2e-stack] uvicorn failed: ${error.message}`);
  process.exit(1);
});
server.on('exit', (code, signal) => {
  if (!stopping) {
    console.error(`[e2e-stack] uvicorn exited ${code ?? signal}`);
    process.exit(code ?? 1);
  }
});
