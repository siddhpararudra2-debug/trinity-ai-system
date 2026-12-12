#!/usr/bin/env node
/**
 * Render every committed Gerber fixture to one inspectable PNG.
 *
 * The sheet has four panels:
 *   1. TOP             board view (F.Cu + F.Mask + F.Silk + outline)
 *   2. BOTTOM          board view from below (B.Cu + B.Mask)
 *   3. EDGE CUTS       the outline layer alone, so closure and corner radii
 *                      are visible directly instead of inferred from a fill
 *   4. PTH DRILL       the drill file alone (F.Mask openings when no holes)
 *
 * @tracespace/cli builds the SVGs and sharp rasterises/composes the contact
 * sheet at tests/gerber-fixtures/renders/<fixture>.png.
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(scriptDir, "..", "..");
const fixtureRoot = path.join(repoRoot, "tests", "gerber-fixtures");
const defaultOutRoot = path.join(fixtureRoot, "out");
const defaultRenderRoot = path.join(fixtureRoot, "renders");
const cliPath = path.join(
  scriptDir,
  "node_modules",
  "@tracespace",
  "cli",
  "index.js",
);
const layerPattern = /\.(gtl|gbl|gts|gbs|gto|gko|drl)$/i;

const PANEL_WIDTH = 720;
const PADDING = 28;
const GAP = 28;
const LABEL_HEIGHT = 30;
const TITLE_HEIGHT = 54;

function parseArgs(argv) {
  const options = {
    outRoot: defaultOutRoot,
    renderRoot: defaultRenderRoot,
    fixtures: [],
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--out") options.outRoot = path.resolve(argv[++i]);
    else if (arg === "--renders") options.renderRoot = path.resolve(argv[++i]);
    else if (arg === "--fixture") options.fixtures.push(argv[++i]);
    else if (arg === "--help" || arg === "-h") {
      console.log(
        "usage: node render.mjs [--out DIR] [--renders DIR] [--fixture NAME]...",
      );
      process.exit(0);
    } else {
      throw new Error(`unknown argument: ${arg}`);
    }
  }
  return options;
}

function fixtureNames(outRoot) {
  return fs
    .readdirSync(outRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .filter((name) =>
      fs
        .readdirSync(path.join(outRoot, name))
        .some((file) => layerPattern.test(file)),
    )
    .sort();
}

function svgsFor(files, extraArgs = []) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "trinity-gerber-"));
  execFileSync(
    process.execPath,
    [cliPath, "--quiet", "--out", scratch, ...extraArgs, ...files],
    { stdio: "pipe" },
  );
  return fs
    .readdirSync(scratch)
    .filter((file) => file.endsWith(".svg"))
    .map((file) => ({ path: path.join(scratch, file), scratch }));
}

async function rasterise(input) {
  return sharp(input, { density: 300 })
    .resize({
      width: PANEL_WIDTH,
      fit: "contain",
      background: "#ffffff",
    })
    .flatten({ background: "#ffffff" })
    .png()
    .toBuffer();
}

/// The individual-layer SVGs are cropped to the artwork bounds, so a drill
/// file with two holes would be a 0.4 mm wide strip. Reuse the board outline
/// SVG's root dimensions so every layer is drawn in board coordinates.
function frameAttributes(edgePath) {
  const text = fs.readFileSync(edgePath, "utf8");
  const match = /width="([^"]+)"\s+height="([^"]+)"\s+viewBox="([^"]+)"/.exec(
    text,
  );
  if (!match) {
    throw new Error(`cannot read board frame from ${edgePath}`);
  }
  // Add a 0.3 mm margin so the outline stroke is fully inside the canvas.
  const margin = 300; // viewBox units are 1/1000 mm
  const mm = (value) => `${(parseFloat(value) + 0.6).toFixed(3)}mm`;
  const [x, y, w, h] = match[3].trim().split(/\s+/).map(Number);
  return {
    width: mm(match[1]),
    height: mm(match[2]),
    viewBox: `${x - margin} ${y - margin} ${w + 2 * margin} ${h + 2 * margin}`,
  };
}

function frameLayer(svgPath, frame) {
  const text = fs.readFileSync(svgPath, "utf8");
  const patched = text
    .replace(/\swidth="[^"]*"/, ` width="${frame.width}"`)
    .replace(/\sheight="[^"]*"/, ` height="${frame.height}"`)
    .replace(/\sviewBox="[^"]*"/, ` viewBox="${frame.viewBox}"`)
    // Exaggerate the 0.05 mm outline stroke so it survives rasterisation,
    // and force black: sharp/librsvg has no CSS context, so currentColor
    // resolves to nothing.
    .replace(/stroke-width="[0-9.]+"/g, 'stroke-width="150"')
    .replaceAll("currentColor", "#000000");
  return Buffer.from(patched);
}

function labelSvg(text) {
  const escaped = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  return Buffer.from(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${PANEL_WIDTH}" height="${LABEL_HEIGHT}">` +
      `<text x="0" y="21" font-family="Arial, sans-serif" font-size="18" fill="#111111">${escaped}</text></svg>`,
  );
}

async function renderFixture(name, outRoot, renderRoot) {
  const sourceDir = path.join(outRoot, name);
  const files = fs
    .readdirSync(sourceDir)
    .filter((file) => layerPattern.test(file))
    .sort()
    .map((file) => path.join(sourceDir, file));
  if (files.length === 0) {
    throw new Error(`${name}: no Gerber/drill files in ${sourceDir}`);
  }
  const edge = files.find((file) => file.toLowerCase().endsWith(".gko"));
  const drill = files.find((file) => file.toLowerCase().endsWith(".drl"));
  const topMask = files.find((file) => file.toLowerCase().endsWith(".gts"));
  if (!edge) {
    throw new Error(`${name}: no Edge_Cuts (.gko) file to render`);
  }

  const created = [];
  try {
    const board = svgsFor(files, ["--noLayer"]);
    created.push(...board.map((entry) => entry.scratch));
    const boardSvg = (suffix) => {
      const match = board.find((entry) => entry.path.includes(suffix));
      if (!match) {
        throw new Error(`${name}: tracespace did not produce ${suffix}`);
      }
      return match.path;
    };

    const edgeArt = svgsFor([edge], ["--noBoard"]);
    created.push(...edgeArt.map((entry) => entry.scratch));
    const frame = frameAttributes(edgeArt[0].path);
    const fourthFiles = drill ?? topMask;
    const fourthArt = svgsFor([fourthFiles], ["--noBoard"]);
    created.push(...fourthArt.map((entry) => entry.scratch));

    const panels = [
      { title: "TOP — F.Cu / F.Mask / F.Silk / outline", svg: boardSvg(".top.svg") },
      { title: "BOTTOM — B.Cu / B.Mask (viewed from below)", svg: boardSvg(".bottom.svg") },
      { title: "EDGE CUTS — closed board outline", svg: frameLayer(edgeArt[0].path, frame) },
      {
        title: drill ? "PTH DRILL — plated holes" : "F.MASK — mask openings",
        svg: frameLayer(fourthArt[0].path, frame),
      },
    ];

    const rendered = [];
    for (const panel of panels) {
      const buffer = await rasterise(panel.svg);
      const meta = await sharp(buffer).metadata();
      rendered.push({ title: panel.title, buffer, width: meta.width, height: meta.height });
    }

    const columns = 2;
    const rows = [rendered.slice(0, 2), rendered.slice(2, 4)];
    const width = PADDING * 2 + columns * PANEL_WIDTH + GAP;
    const rowHeights = rows.map(
      (row) => Math.max(...row.map((panel) => panel.height)) + LABEL_HEIGHT,
    );
    const height =
      TITLE_HEIGHT + PADDING + rowHeights.reduce((sum, item) => sum + item, 0) +
      GAP + PADDING;

    const title = Buffer.from(
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">` +
        `<rect width="100%" height="100%" fill="#ffffff"/>` +
        `<text x="${PADDING}" y="36" font-family="Arial, sans-serif" font-size="22" fill="#111111">` +
        `${name} — fabrication render (tracespace)</text></svg>`,
    );

    const composites = [{ input: title, top: 0, left: 0 }];
    let y = TITLE_HEIGHT + PADDING;
    rows.forEach((row, rowIndex) => {
      let x = PADDING;
      for (const panel of row) {
        composites.push({ input: labelSvg(panel.title), top: y, left: x });
        composites.push({
          input: panel.buffer,
          top: y + LABEL_HEIGHT,
          left: x + Math.round((PANEL_WIDTH - panel.width) / 2),
        });
        x += PANEL_WIDTH + GAP;
      }
      y += rowHeights[rowIndex] + GAP;
    });

    const sheet = await sharp({
      create: { width, height, channels: 3, background: "#ffffff" },
    })
      .composite(composites)
      .png()
      .toBuffer();

    fs.mkdirSync(renderRoot, { recursive: true });
    const target = path.join(renderRoot, `${name}.png`);
    fs.writeFileSync(target, sheet);
    return target;
  } finally {
    for (const scratch of created) {
      fs.rmSync(scratch, { recursive: true, force: true });
    }
  }
}

const options = parseArgs(process.argv.slice(2));
const names =
  options.fixtures.length > 0 ? options.fixtures : fixtureNames(options.outRoot);
if (names.length === 0) {
  throw new Error(`no fixture outputs under ${options.outRoot}`);
}
for (const name of names) {
  const target = await renderFixture(name, options.outRoot, options.renderRoot);
  console.log(`[OK] ${name}: ${target}`);
}
