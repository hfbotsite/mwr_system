import type { NextConfig } from "next";

/**
 * Web Admin security headers (mirrors the Mini App config, hardened for an
 * internal staff tool — no Telegram iframe, frame-ancestors 'none').
 *
 * NOTE before public deployment (DECISION_LOG tech item 15): the CSP below
 * has no nonce/'unsafe-inline' for script-src; Next.js App Router inline
 * hydration scripts may be blocked in a real browser. Add a nonce-based
 * middleware (official Next.js CSP pattern) and verify the app renders in
 * a real browser before exposing this over HTTPS.
 */
const isProd = process.env.NODE_ENV === "production";

if (isProd && process.env.NEXT_PUBLIC_DEV_INITDATA) {
  throw new Error("NEXT_PUBLIC_DEV_INITDATA must not be set in production builds");
}

const csp = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  `connect-src 'self'${process.env.NEXT_PUBLIC_API_BASE_URL?.startsWith("https://") ? ` ${process.env.NEXT_PUBLIC_API_BASE_URL}` : ""}`,
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  // The @tailwindcss/turbopack loader rule is REQUIRED for the Tailwind v4
  // CSS pipeline (same as the Mini App config): without it Turbopack cannot
  // resolve CSS package imports like `@import "tw-animate-css"`.
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  experimental: {
    // The dev server caps a proxied API request at 30 s by default and
    // answers 500. AI generation takes up to 90 s (the adapter timeout), so a
    // finished draft was lost on the way back to the Studio.
    proxyTimeout: 120_000,
  },
  async rewrites() {
    // Same-origin API proxy for local dev (and prod-behind-proxy): the
    // browser talks to the Next.js origin only, so no CORS setup is needed
    // in the backend. NEXT_PUBLIC_API_BASE_URL empty → apiFetch uses
    // relative /api/v1/... URLs (see src/lib/api.ts).
    const api = process.env.API_PROXY_ORIGIN ?? "http://127.0.0.1:8001";
    return [
      {
        source: "/api/v1/:path*",
        destination: `${api}/api/v1/:path*`,
      },
    ];
  },
  async headers() {
    if (!isProd) {
      return [];
    }
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          {
            key: "Strict-Transport-Security",
            value: "max-age=63072000; includeSubDomains",
          },
          { key: "X-Content-Type-Options", value: "nosniff" },
        ],
      },
    ];
  },
};

export default nextConfig;
