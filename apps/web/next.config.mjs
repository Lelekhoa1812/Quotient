/**
 * Motivation vs Logic
 * Motivation: The portal must call MCP on the same origin as the page. A second
 * meetings REST surface would break the partner contract.
 * Logic: Rewrite only `/mcp` to the Quotient MCP server. The `@` alias is set
 * on the bundler so App Router imports resolve from this package root.
 *
 * Bugs vs Fixes
 * Bug: app/mcp/page.tsx matches /mcp, so an afterFiles rewrite never ran and
 * the portal client received the contract page instead of MCP.
 * Fix: beforeFiles rewrite when Accept carries text/event-stream. A browser
 * navigation still renders the contract page.
 *
 * Bugs vs Fixes
 * Bug: On staging CloudFront sends every /mcp request to the API, so the contract page at /mcp answered HTTP 401 and could not be opened.
 * Fix: The page lives at /mcp-guide. A browser that opens /mcp on a local run is sent there.
 */
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const mcp = process.env.QUOTIENT_MCP_URL ?? "http://127.0.0.1:8080/mcp";

/**
 * Baseline hardening for every page. A script/connect CSP is deliberately not set here: recordings go straight to the
 * object store from the browser and the host differs per deployment, so a blind allow-list would break uploads.
 * These directives and headers hold wherever the portal is hosted.
 */
const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'" },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Keep live development output separate from production builds. `next build`
  // otherwise replaces files the running `next dev` process is serving.
  distDir: process.env.QUOTIENT_NEXT_DIST_DIR ?? (process.env.NODE_ENV === "development" ? ".next-dev" : ".next"),
  poweredByHeader: false,
  eslint: { ignoreDuringBuilds: true },
  webpack(config) {
    config.resolve.alias = {
      ...config.resolve.alias,
      "@/components": path.join(root, "components"),
      "@/lib": path.join(root, "lib"),
    };
    return config;
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
  async redirects() {
    return [{ source: "/mcp", missing: [{ type: "header", key: "accept", value: "(application/json, )?text/event-stream" }], has: [{ type: "header", key: "accept", value: "text/html.*" }], destination: "/mcp-guide", permanent: false }];
  },
  async rewrites() {
    return {
      beforeFiles: [
        {
          source: "/mcp",
          has: [{ type: "header", key: "accept", value: "(application/json, )?text/event-stream" }],
          destination: mcp,
        },
      ],
      // The shell pings these on load to wake the API; without a rewrite they 404 on the portal origin.
      afterFiles: [
        { source: "/health", destination: new URL("/health", mcp).toString() },
        { source: "/warmup", destination: new URL("/warmup", mcp).toString() },
      ],
    };
  },
};

export default nextConfig;
