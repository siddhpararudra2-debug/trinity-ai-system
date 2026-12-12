import fs from 'node:fs';
import path from 'node:path';

/**
 * Resolved run mode, written by frontend/global-setup.ts. The fallback keeps
 * a direct `playwright test` invocation honest if global setup is disabled.
 */
type ModeFile = {
  mode: 'native' | 'no-native';
  state: string;
  exe: string | null;
};

function detect(): ModeFile {
  const modeFile = path.resolve(__dirname, '.mode.json');
  try {
    return JSON.parse(fs.readFileSync(modeFile, 'utf8')) as ModeFile;
  } catch {
    const exe = path.resolve(
      __dirname,
      '..',
      '..',
      'app',
      'native',
      'build',
      'release-vcpkg',
      'Release',
      'Trinity.exe',
    );
    return fs.existsSync(exe)
      ? { mode: 'native', state: 'binary present', exe }
      : { mode: 'no-native', state: 'binary absent', exe: null };
  }
}

export const MODE = detect();
export const NATIVE_MODE = MODE.mode === 'native';
