import type { NextConfig } from "next";

// Static export is a packaging-mode choice, not a default: `next start`
// cannot serve an exported build, so the desktop dev/start flow, which
// still runs `next start`, keeps the normal output. The packager sets
// TRINITY_STATIC_EXPORT=1 before `next build` to emit an `out/` directory
// that the FastAPI backend serves directly, removing Node from the
// shipped bundle entirely.
const staticExport = process.env.TRINITY_STATIC_EXPORT === "1";
const devApiOrigin = (
  process.env.TRINITY_DEV_API_ORIGIN ?? "http://127.0.0.1:8000"
).replace(/\/+$/, "");

const nextConfig: NextConfig = {
  // The standalone chat UI owns "/", so the engineering workspace lives
  // under "/app". basePath is inlined at build time; every next/link and
  // router navigation is prefixed automatically.
  basePath: "/app",
  ...(staticExport ? { output: "export" as const } : {}),
  // Development only: browser calls stay same-origin (/api) and Next proxies
  // them to FastAPI. Static export is served by FastAPI itself (same-origin)
  // and does not support rewrites.
  ...(process.env.NODE_ENV === "development" && !staticExport
    ? {
        async rewrites() {
          return [
            {
              source: "/api/:path*",
              destination: `${devApiOrigin}/api/:path*`,
              basePath: false,
            },
          ];
        },
      }
    : {}),
  turbopack: {
    root: __dirname,
  },
};

export default nextConfig;
