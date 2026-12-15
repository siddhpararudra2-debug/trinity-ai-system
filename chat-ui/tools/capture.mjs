/**
 * Capture the chat UI at the two required viewports.
 *
 * Usage:
 *   node chat-ui/tools/capture.mjs --root chat-ui --out chat-ui/baseline
 *
 * Two kinds of image are written per state:
 *   <name>.png        the UI as shipped (video + motion visible)
 *   <name>-stable.png motion frozen and the full-screen video hidden, so the
 *                     foreground can be compared pixel-for-pixel between the
 *                     original and the integrated copy.
 *
 * A chat with exactly two messages is seeded through localStorage so the
 * baseline and the integrated run render the same conversation; no backend
 * and no network are needed for it.
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from '@playwright/test';

const args = new Map();
for (let i = 2; i < process.argv.length; i += 2) {
  args.set(process.argv[i].replace(/^--/, ''), process.argv[i + 1]);
}
const root = path.resolve(args.get('root') ?? 'chat-ui');
const out = path.resolve(args.get('out') ?? 'chat-ui/baseline');
const port = Number(args.get('port') ?? 8481);
// When --url is supplied the script captures a running stack (for example the
// FastAPI server that mounts the chat UI at "/") instead of serving files.
const externalUrl = (args.get('url') ?? '').replace(/\/+$/, '');
const origin = externalUrl || `http://127.0.0.1:${port}`;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.mp4': 'video/mp4',
  '.svg': 'image/svg+xml',
};

const server = http.createServer((req, res) => {
  const url = new URL(req.url ?? '/', `http://127.0.0.1:${port}`);
  const rel = url.pathname === '/' ? 'chatbot.ui.html' : url.pathname.replace(/^\/+/, '');
  const file = path.resolve(root, rel);
  if (!file.startsWith(root + path.sep)) {
    res.writeHead(403).end('forbidden');
    return;
  }
  fs.readFile(file, (error, data) => {
    if (error) {
      res.writeHead(404).end('not found');
      return;
    }
    res.writeHead(200, { 'content-type': MIME[path.extname(file)] ?? 'application/octet-stream' });
    res.end(data);
  });
});

const SEED = `(() => {
  const messages = [
    { role: 'user', content: 'Create a 50 mm quadcopter frame' },
    { role: 'assistant', content: 'I can help plan the quadcopter. What size, payload, flight time, operating environment, and budget should I design around?' }
  ];
  localStorage.setItem('trinty-chats', JSON.stringify([
    { id: 'baseline-chat', title: messages[0].content, updatedAt: 1700000000000, messages }
  ]));
  localStorage.setItem('trinty-active-chat', 'baseline-chat');
})();`;

const STABLE_CSS = `
  *, *::before, *::after { animation: none !important; transition: none !important; }
  #hero-motion { visibility: hidden !important; }
`;

const VIEWPORTS = [
  { name: 'desktop-1440x900', width: 1440, height: 900, mobile: false },
  { name: 'mobile-390x844', width: 390, height: 844, mobile: true },
];

async function capture(page, name, stable, outDir) {
  if (stable) await page.addStyleTag({ content: STABLE_CSS });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(stable ? 150 : 500);
  const file = path.join(outDir, `${name}${stable ? '-stable' : ''}.png`);
  await page.screenshot({ path: file, animations: 'disabled' });
  console.log(`  ${path.relative(process.cwd(), file)}`);
}

async function main() {
  fs.mkdirSync(out, { recursive: true });
  if (!externalUrl) await new Promise((resolve) => server.listen(port, '127.0.0.1', resolve));
  const browser = await chromium.launch();
  try {
    for (const viewport of VIEWPORTS) {
      console.log(`[${viewport.name}]`);
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: 1,
        reducedMotion: 'reduce',
        isMobile: viewport.mobile,
        hasTouch: viewport.mobile,
      });

      // Home, without any saved conversation.
      let page = await context.newPage();
      await page.goto(`${origin}/`, { waitUntil: 'load' });
      await capture(page, `${viewport.name}-home`, false, out);
      await capture(page, `${viewport.name}-home`, true, out);

      // Settings panel open.
      await page.getByRole('button', { name: 'Open settings' }).click();
      await capture(page, `${viewport.name}-settings`, false, out);
      await capture(page, `${viewport.name}-settings`, true, out);
      await page.close();

      // A conversation with exactly two messages, seeded so both runs match.
      page = await context.newPage();
      await page.addInitScript(SEED);
      await page.goto(`${origin}/`, { waitUntil: 'load' });
      await page.locator('.message-row').first().waitFor();
      await capture(page, `${viewport.name}-chat`, false, out);
      await capture(page, `${viewport.name}-chat`, true, out);
      await page.close();

      await context.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
